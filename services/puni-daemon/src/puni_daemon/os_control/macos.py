"""macOS adapter:
- Spotlight (mdfind) + recursive Applications discovery (finds Chrome PWAs / desktop apps first)
- AXUIElement interactive tree with logical (x, y) bounding-box centers
- Retina-scaled local JPEG screen capture for multimodal VLM grounding
- Quartz CGEvent mouse click / double-click / right-click, Unicode typing, key combos, and scrolling
"""
from __future__ import annotations

import base64
import difflib
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any, Optional

from ..errors import PermissionMissing
from ..safety.tiers import ActionSpec
from .base import ScreenState, UIElement, UINode, WindowInfo

_APP_DIRS = (
    Path.home() / "Applications" / "Chrome Apps.localized",
    Path.home() / "Applications",
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
)
_APP_ALIASES: dict[str, str] = {
    "apple music": "Music",
    "photos": "Photos",
    "photo": "Photos",
    "chrome": "Google Chrome",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "settings": "System Settings",
    "system preferences": "System Settings",
    "finder": "Finder",
}
_WEB_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "google": "https://www.google.com",
}

_INTERACTIVE_ROLES = frozenset({
    "AXButton", "AXTextField", "AXSearchField", "AXTextArea", "AXSecureTextField",
    "AXLink", "AXImage", "AXCell", "AXCheckBox", "AXRadioButton", "AXPopUpButton",
    "AXMenuItem", "AXMenuButton", "AXTabGroup", "AXComboBox", "AXStaticText",
})

# macOS virtual keycodes (Carbon Events.h)
_KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "return": 36, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "backspace": 51, "delete": 51, "escape": 53, "esc": 53, "forwarddelete": 117,
    "left": 123, "right": 124, "down": 125, "up": 126,
}


def _ax():
    try:
        import ApplicationServices as AS  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pyobjc not installed: run `uv sync --extra macos`") from e
    return AS


def _quartz():
    try:
        import Quartz  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pyobjc Quartz not installed: run `uv sync --extra macos`") from e
    return Quartz


def _ax_attr(AS: Any, element: Any, attr: str) -> Optional[Any]:
    try:
        err, value = AS.AXUIElementCopyAttributeValue(element, attr, None)
        return value if err == 0 else None
    except Exception:
        return None


def _ax_rect(AS: Any, element: Any) -> Optional[tuple[int, int, int, int]]:
    pos_val = _ax_attr(AS, element, AS.kAXPositionAttribute)
    size_val = _ax_attr(AS, element, AS.kAXSizeAttribute)
    if pos_val is None or size_val is None:
        return None
    try:
        ok_p, pt = AS.AXValueGetValue(pos_val, AS.kAXValueCGPointType, None)
        ok_s, sz = AS.AXValueGetValue(size_val, AS.kAXValueCGSizeType, None)
        if not (ok_p and ok_s):
            return None
        w, h = int(round(sz.width)), int(round(sz.height))
        if w <= 1 or h <= 1:
            return None
        cx = int(round(pt.x + sz.width / 2.0))
        cy = int(round(pt.y + sz.height / 2.0))
        return cx, cy, w, h
    except Exception:
        return None


def _discover_apps() -> dict[str, Path]:
    """Map lowercase app stem -> full .app bundle Path (prefers user/downloaded apps first)."""
    found: dict[str, Path] = {}
    for base in _APP_DIRS:
        if not base.is_dir():
            continue
        for p in base.rglob("*.app"):
            # Skip nested helper .app bundles inside another .app/Contents
            if ".app/Contents/" in str(p):
                continue
            found.setdefault(p.stem.lower(), p)
    try:
        res = subprocess.run(
            ["mdfind", "kMDItemKind == 'Application'"],
            capture_output=True, text=True, timeout=2.5, check=False,
        )
        for line in res.stdout.splitlines():
            p = Path(line.strip())
            if p.suffix == ".app" and ".app/Contents/" not in str(p):
                found.setdefault(p.stem.lower(), p)
    except Exception:
        pass
    return found


def _resolve_macos_target(raw: str) -> tuple[list[str], str]:
    key = raw.strip().lower()
    apps = _discover_apps()
    # 1. Exact installed desktop/PWA bundle ALWAYS wins (e.g. downloaded YouTube.app)
    if key in apps:
        p = apps[key]
        return ["open", str(p)], p.stem
    # 2. Alias -> installed bundle or -a
    if key in _APP_ALIASES:
        alias = _APP_ALIASES[key]
        if alias.lower() in apps:
            return ["open", str(apps[alias.lower()])], alias
        return ["open", "-a", alias], alias
    # 3. Fuzzy match installed desktop apps
    close = difflib.get_close_matches(key, apps.keys(), n=1, cutoff=0.76)
    if close:
        p = apps[close[0]]
        return ["open", str(p)], p.stem
    # 4. Fallback web shortcut only when no desktop app matched
    if key in _WEB_SHORTCUTS:
        return ["open", _WEB_SHORTCUTS[key]], f"{key.title()} (web)"
    return ["open", "-a", raw], raw


class MacOSAdapter:
    name = "macos"

    def __init__(self, preferred_apps: Optional[dict[str, str]] = None) -> None:
        self.preferred_apps: dict[str, str] = preferred_apps if preferred_apps is not None else {}

    def permissions(self) -> dict[str, bool]:
        perms: dict[str, bool] = {}
        try:
            AS = _ax()
            perms["accessibility"] = bool(AS.AXIsProcessTrusted())
        except RuntimeError:
            perms["accessibility"] = False
        try:
            Q = _quartz()
            if hasattr(Q, "CGPreflightScreenCaptureAccess"):
                perms["screen_recording"] = bool(Q.CGPreflightScreenCaptureAccess())
        except RuntimeError:
            pass
        return perms

    def _require_ax(self):
        AS = _ax()
        if not AS.AXIsProcessTrusted():
            raise PermissionMissing("accessibility", "AXIsProcessTrusted() returned false")
        return AS

    def logical_screen_size(self) -> tuple[int, int]:
        Q = _quartz()
        did = Q.CGMainDisplayID()
        return int(Q.CGDisplayPixelsWide(did)), int(Q.CGDisplayPixelsHigh(did))

    def active_window(self) -> WindowInfo:
        from AppKit import NSWorkspace  # type: ignore

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        name = str(app.localizedName()) if app else None
        pid = int(app.processIdentifier()) if app else None
        title = None
        AS = _ax()
        if pid is not None and AS.AXIsProcessTrusted():
            ax_app = AS.AXUIElementCreateApplication(pid)
            win = _ax_attr(AS, ax_app, AS.kAXFocusedWindowAttribute)
            if win is not None:
                t = _ax_attr(AS, win, AS.kAXTitleAttribute)
                title = str(t) if t is not None else None
        return WindowInfo(app_name=name, pid=pid, title=title)

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        AS = self._require_ax()
        info = self.active_window()
        if info.pid is None:
            return UINode(role="root")
        ax_app = AS.AXUIElementCreateApplication(info.pid)
        win = _ax_attr(AS, ax_app, AS.kAXFocusedWindowAttribute)
        if win is None:
            return UINode(role="AXApplication", title=info.app_name)

        def walk(el: Any, depth: int) -> UINode:
            role = _ax_attr(AS, el, AS.kAXRoleAttribute)
            title = _ax_attr(AS, el, AS.kAXTitleAttribute) or _ax_attr(AS, el, AS.kAXDescriptionAttribute)
            node = UINode(role=str(role or "?"), title=str(title) if title else None)
            if depth < max_depth:
                for child in (_ax_attr(AS, el, AS.kAXChildrenAttribute) or [])[:50]:
                    node.children.append(walk(child, depth + 1))
            return node

        return walk(win, 0)

    def _collect_elements(self, max_items: int = 75, max_depth: int = 8) -> list[UIElement]:
        AS = _ax()
        if not AS.AXIsProcessTrusted():
            return []
        info = self.active_window()
        if info.pid is None:
            return []
        ax_app = AS.AXUIElementCreateApplication(info.pid)
        root = _ax_attr(AS, ax_app, AS.kAXFocusedWindowAttribute) or ax_app
        sw, sh = self.logical_screen_size()
        out: list[UIElement] = []

        def visit(el: Any, depth: int) -> None:
            if len(out) >= max_items or depth > max_depth:
                return
            role = str(_ax_attr(AS, el, AS.kAXRoleAttribute) or "")
            label_raw = (
                _ax_attr(AS, el, AS.kAXTitleAttribute)
                or _ax_attr(AS, el, AS.kAXDescriptionAttribute)
                or _ax_attr(AS, el, "AXPlaceholderValue")
            )
            label = str(label_raw).strip() if label_raw else ""
            val_raw = _ax_attr(AS, el, AS.kAXValueAttribute)
            val = str(val_raw).strip() if isinstance(val_raw, (str, int, float)) and str(val_raw).strip() else None
            if role in _INTERACTIVE_ROLES and (label or role in {"AXTextField", "AXSearchField", "AXImage", "AXCell", "AXSecureTextField"}):
                rect = _ax_rect(AS, el)
                if rect is not None:
                    cx, cy, w, h = rect
                    if 0 <= cx <= sw and 0 <= cy <= sh:
                        out.append(UIElement(
                            id=len(out) + 1,
                            role=role,
                            label=(label or role)[:80],
                            x=cx, y=cy, width=w, height=h,
                            value=val[:60] if val and role != "AXSecureTextField" else None,
                        ))
            for child in (_ax_attr(AS, el, AS.kAXChildrenAttribute) or [])[:60]:
                if len(out) >= max_items:
                    break
                visit(child, depth + 1)

        visit(root, 0)
        return out

    def _capture_screenshot_b64(self) -> tuple[Optional[str], Optional[str]]:
        try:
            Q = _quartz()
            if hasattr(Q, "CGPreflightScreenCaptureAccess") and not Q.CGPreflightScreenCaptureAccess():
                if hasattr(Q, "CGRequestScreenCaptureAccess"):
                    Q.CGRequestScreenCaptureAccess()
        except Exception:
            pass
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            path = Path(tmp.name)
        try:
            r = subprocess.run(
                ["/usr/sbin/screencapture", "-x", "-t", "jpg", str(path)],
                capture_output=True, text=True, timeout=4, check=False,
            )
            if r.returncode != 0 or not path.exists() or path.stat().st_size < 512:
                return None, "Screen Recording permission missing (System Settings > Privacy & Security > Screen Recording)"
            subprocess.run(
                ["/usr/bin/sips", "-Z", "1440", "-s", "formatOptions", "72", str(path)],
                capture_output=True, timeout=4, check=False,
            )
            return base64.b64encode(path.read_bytes()).decode("ascii"), None
        except Exception as e:
            return None, str(e)
        finally:
            path.unlink(missing_ok=True)

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        sw, sh = self.logical_screen_size()
        win = self.active_window()
        elements = self._collect_elements()
        b64, err = self._capture_screenshot_b64() if include_screenshot else (None, None)
        return ScreenState(window=win, screen_width=sw, screen_height=sh,
                           elements=elements, screenshot_jpeg_b64=b64, screenshot_error=err)

    # --- Quartz low-level input -------------------------------------------------
    def _mouse_click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self._require_ax()
        Q = _quartz()
        pt = Q.CGPoint(float(x), float(y))
        Q.CGWarpMouseCursorPosition(pt)
        time.sleep(0.03)
        if button == "right":
            down_t, up_t, btn = Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight
        else:
            down_t, up_t, btn = Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft
        for i in range(1, max(1, clicks) + 1):
            ev_d = Q.CGEventCreateMouseEvent(None, down_t, pt, btn)
            ev_u = Q.CGEventCreateMouseEvent(None, up_t, pt, btn)
            Q.CGEventSetIntegerValueField(ev_d, Q.kCGMouseEventClickState, i)
            Q.CGEventSetIntegerValueField(ev_u, Q.kCGMouseEventClickState, i)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_d)
            time.sleep(0.025)
            Q.CGEventPost(Q.kCGHIDEventTap, ev_u)
            if i < clicks:
                time.sleep(0.04)

    def _key_press(self, key: str, modifiers: list[str] | None = None) -> None:
        self._require_ax()
        Q = _quartz()
        k = key.strip().lower()
        if k not in _KEYCODES:
            raise ValueError(f"unsupported key: {key!r}")
        code = _KEYCODES[k]
        flags = 0
        for m in modifiers or []:
            ml = m.lower()
            if ml in {"cmd", "command", "super"}:
                flags |= Q.kCGEventFlagMaskCommand
            elif ml == "shift":
                flags |= Q.kCGEventFlagMaskShift
            elif ml in {"alt", "option", "opt"}:
                flags |= Q.kCGEventFlagMaskAlternate
            elif ml in {"ctrl", "control"}:
                flags |= Q.kCGEventFlagMaskControl
        down = Q.CGEventCreateKeyboardEvent(None, code, True)
        up = Q.CGEventCreateKeyboardEvent(None, code, False)
        if flags:
            Q.CGEventSetFlags(down, flags)
            Q.CGEventSetFlags(up, flags)
        Q.CGEventPost(Q.kCGHIDEventTap, down)
        time.sleep(0.02)
        Q.CGEventPost(Q.kCGHIDEventTap, up)

    def _type_unicode(self, text: str) -> None:
        self._require_ax()
        Q = _quartz()
        # Chunk into 16 UTF-16 code units per event for universal app compatibility
        for i in range(0, len(text), 16):
            chunk = text[i : i + 16]
            down = Q.CGEventCreateKeyboardEvent(None, 0, True)
            up = Q.CGEventCreateKeyboardEvent(None, 0, False)
            Q.CGEventKeyboardSetUnicodeString(down, len(chunk), chunk)
            Q.CGEventKeyboardSetUnicodeString(up, len(chunk), chunk)
            Q.CGEventPost(Q.kCGHIDEventTap, down)
            time.sleep(0.012)
            Q.CGEventPost(Q.kCGHIDEventTap, up)
            time.sleep(0.012)

    def _scroll(self, dx: int, dy: int, x: Optional[int] = None, y: Optional[int] = None) -> None:
        self._require_ax()
        Q = _quartz()
        if x is not None and y is not None:
            Q.CGWarpMouseCursorPosition(Q.CGPoint(float(x), float(y)))
            time.sleep(0.02)
        ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 2, int(dy), int(dx))
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def perform(self, action: ActionSpec) -> str:
        if action.args.get("dry_run"):
            return f"dry-run ok: {action.kind}"
        k = action.kind
        a = action.args
        if k == "app.open":
            app = str(a.get("app", "")).strip()
            if not app or "/" in app:
                raise ValueError("app.open requires a plain application name")
            pref = self.preferred_apps.get(app.lower())
            if pref and Path(pref).exists():
                subprocess.run(["open", pref], check=True, timeout=10)
                time.sleep(0.8)
                return f"opened preferred {Path(pref).stem}"
            cmd, resolved = _resolve_macos_target(app)
            subprocess.run(cmd, check=True, timeout=10)
            time.sleep(0.8)  # allow window to focus
            return f"opened {resolved}"
        if k == "url.open":
            url = str(a.get("url", "")).strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("url.open requires http(s) URL")
            subprocess.run(["open", url], check=True, timeout=10)
            time.sleep(0.8)
            return f"opened {url}"
        if k in {"click", "double_click", "right_click"}:
            x, y = int(a["x"]), int(a["y"])
            clicks = 2 if k == "double_click" else int(a.get("clicks", 1))
            btn = "right" if k == "right_click" else str(a.get("button", "left"))
            self._mouse_click(x, y, button=btn, clicks=clicks)
            return f"{k} @({x},{y})"
        if k == "type.text":
            if "x" in a and "y" in a and a["x"] is not None and a["y"] is not None:
                self._mouse_click(int(a["x"]), int(a["y"]), clicks=1)
                time.sleep(0.12)
            if a.get("clear"):
                self._key_press("a", ["cmd"])
                time.sleep(0.04)
                self._key_press("backspace")
                time.sleep(0.04)
            txt = action.text if action.text is not None else str(a.get("text", ""))
            if txt:
                self._type_unicode(txt)
            if a.get("submit"):
                time.sleep(0.08)
                self._key_press("return")
            return f"typed {len(txt)} chars" + (" + Return" if a.get("submit") else "")
        if k == "key.press":
            key = str(a.get("key", ""))
            mods = list(a.get("modifiers") or [])
            self._key_press(key, mods)
            return f"key {'+'.join(mods + [key])}"
        if k == "scroll":
            self._scroll(int(a.get("dx", 0)), int(a.get("dy", -5)), a.get("x"), a.get("y"))
            return f"scrolled dy={a.get('dy', -5)}"
        if k == "wait":
            secs = max(0.1, min(float(a.get("seconds", 1.0)), 5.0))
            time.sleep(secs)
            return f"waited {secs:.1f}s"
        if k == "file.search":
            return self._file_search(str(a.get("query", "")), a.get("folder"))
        if k in {"file.open", "file.reveal"}:
            return self._file_open_or_reveal(str(a.get("path", "")), reveal=(k == "file.reveal"))
        if k == "clipboard.read":
            r = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3, check=False)
            return (r.stdout or "")[:1500]
        if k == "clipboard.write":
            txt = action.text if action.text is not None else str(a.get("text", ""))
            subprocess.run(["pbcopy"], input=txt, text=True, timeout=3, check=True)
            return f"copied {len(txt)} chars to clipboard"
        if k == "system.status":
            return self._system_status()
        if k == "system.control":
            return self._system_control(str(a.get("command", "")), a.get("value"))
        if k == "shell.exec":
            cmd_str = str(a.get("command", "")).strip()
            if not cmd_str:
                raise ValueError("shell.exec requires command")
            r = subprocess.run(
                cmd_str, shell=True, cwd=str(Path.home()),
                capture_output=True, text=True, timeout=15, check=False,
            )
            out = ((r.stdout or "") + ("\n" + r.stderr if r.stderr else "")).strip()
            return f"exit={r.returncode}: {out[:600]}"
        if k == "tree.inspect":
            return str(self.inspect_tree().to_dict())[:2000]
        if k == "window.active":
            w = self.active_window()
            return f"{w.app_name} — {w.title}"
        raise NotImplementedError(f"{k} not implemented")

    # --- File, System, Media & Clipboard helpers -------------------------------
    def _safe_home_path(self, raw_path: str) -> Path:
        p = Path(raw_path).expanduser().resolve()
        home = Path.home().resolve()
        if p != home and home not in p.parents:
            raise ValueError(f"path must be inside {home}: {p}")
        if not p.exists():
            raise FileNotFoundError(str(p))
        return p

    def _file_search(self, query: str, folder: Optional[str] = None) -> str:
        q = query.strip().replace("'", "").replace('"', "")
        roots = [Path.home() / "Downloads", Path.home() / "Desktop", Path.home() / "Documents"]
        if folder:
            cand = (Path.home() / folder.strip("/")).resolve()
            if cand.exists() and Path.home().resolve() in cand.parents:
                roots = [cand]
        matches: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            try:
                if q:
                    r = subprocess.run(
                        ["mdfind", "-onlyin", str(root), f"kMDItemDisplayName == '*{q}*'cd"],
                        capture_output=True, text=True, timeout=4, check=False,
                    )
                    for line in r.stdout.splitlines():
                        p = Path(line.strip())
                        if p.exists():
                            matches.append(p)
                else:
                    matches.extend(sorted(root.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)[:8])
            except Exception:
                continue
        unique = list(dict.fromkeys(matches))
        unique.sort(key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True)
        if not unique:
            return f"no files matching {q!r}"
        return "\n".join(str(p) for p in unique[:8])

    def _file_open_or_reveal(self, raw_path: str, *, reveal: bool) -> str:
        p = self._safe_home_path(raw_path)
        cmd = ["open", "-R", str(p)] if reveal else ["open", str(p)]
        subprocess.run(cmd, check=True, timeout=6)
        return f"{'revealed' if reveal else 'opened'} {p.name}"

    def _system_status(self) -> str:
        batt = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3, check=False).stdout.strip()
        vol = subprocess.run(
            ["osascript", "-e", "output volume of (get volume settings)"],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout.strip()
        w = self.active_window()
        return f"battery: {batt.splitlines()[-1] if batt else 'unknown'} | volume: {vol}% | active: {w.app_name}"

    def _system_control(self, command: str, value: Any = None) -> str:
        c = command.strip().lower()
        if c == "volume_set":
            v = max(0, min(int(value if value is not None else 50), 100))
            subprocess.run(["osascript", "-e", f"set volume output volume {v}"], check=True, timeout=4)
            return f"volume set to {v}%"
        if c in {"volume_up", "volume_down"}:
            delta = 15 if c == "volume_up" else -15
            script = f"set volume output volume ((output volume of (get volume settings)) + ({delta}))"
            subprocess.run(["osascript", "-e", script], check=True, timeout=4)
            return c
        if c in {"mute", "unmute"}:
            flag = "true" if c == "mute" else "false"
            subprocess.run(["osascript", "-e", f"set volume output muted {flag}"], check=True, timeout=4)
            return c
        if c in {"play_pause", "next_track", "prev_track"}:
            apple_cmd = {"play_pause": "playpause", "next_track": "next track", "prev_track": "previous track"}[c]
            for player in ("Music", "Spotify"):
                r = subprocess.run(
                    ["osascript", "-e", f'if application "{player}" is running then tell application "{player}" to {apple_cmd}'],
                    capture_output=True, timeout=4, check=False,
                )
                if r.returncode == 0:
                    pass
            return c
        if c == "dark_mode_toggle":
            subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to tell appearance preferences to set dark mode to not dark mode'],
                check=True, timeout=5,
            )
            return "toggled dark mode"
        if c == "fullscreen":
            self._key_press("f", ["ctrl", "cmd"])
            return "toggled fullscreen"
        if c == "minimize":
            self._key_press("m", ["cmd"])
            return "minimized window"
        raise ValueError(f"unsupported system.control command: {command!r}")
