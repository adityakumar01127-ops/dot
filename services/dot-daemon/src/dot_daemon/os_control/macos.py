"""macOS adapter:
- Spotlight (mdfind) + recursive Applications discovery (finds Chrome PWAs / desktop apps first)
- AXUIElement interactive tree with logical (x, y) bounding-box centers
- Retina-scaled local JPEG screen capture for multimodal VLM grounding
- Quartz CGEvent mouse click / double-click / right-click, Unicode typing, key combos, and scrolling
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import difflib
import os
from pathlib import Path
import subprocess
import tempfile
import threading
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

import urllib.parse

_OVERLAY_OWNERS = frozenset({"Dot", "dot-hud", "puni-dot", "Window Server", "Dock", "Control Center", "Notification Center"})
_BROWSER_APP_HINTS = ("safari", "chrome", "opera", "brave", "arc", "edge", "firefox")
_INTERACTIVE_ROLES = frozenset({
    "AXButton", "AXTextField", "AXSearchField", "AXTextArea", "AXSecureTextField",
    "AXLink", "AXImage", "AXCell", "AXCheckBox", "AXRadioButton", "AXPopUpButton",
    "AXMenuItem", "AXMenuButton", "AXTabGroup", "AXComboBox", "AXStaticText", "AXRow",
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


_APP_CACHE_LOCK = threading.Lock()
_APP_CACHE: dict[str, Path] = {}
_APP_CACHE_TS: float = 0.0
_APP_CACHE_TTL_S = 60.0
_SCREEN_RECORDING_REQUESTED = False


def _scan_app_dir(base: Path, found: dict[str, Path], max_depth: int = 2) -> None:
    """Fast bounded walk for .app bundles without descending into .app/Contents trees."""
    stack: list[tuple[Path, int]] = [(base, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    if name.endswith(".app"):
                        p = Path(entry.path)
                        found.setdefault(p.stem.lower(), p)
                        continue  # Never descend into .app/Contents/...
                    if depth < max_depth:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append((Path(entry.path), depth + 1))
                        except OSError:
                            continue
        except OSError:
            continue


def _discover_apps(*, force_refresh: bool = False) -> dict[str, Path]:
    """Map lowercase app stem -> full .app bundle Path (prefers user/downloaded apps first).

    Cached for 60s so repeated `app.open` calls resolve in <0.1 ms instead of walking disk.
    """
    global _APP_CACHE, _APP_CACHE_TS
    now = time.monotonic()
    with _APP_CACHE_LOCK:
        if not force_refresh and _APP_CACHE and (now - _APP_CACHE_TS) < _APP_CACHE_TTL_S:
            return dict(_APP_CACHE)

    found: dict[str, Path] = {}
    for base in _APP_DIRS:
        _scan_app_dir(base, found, max_depth=2)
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

    with _APP_CACHE_LOCK:
        _APP_CACHE = dict(found)
        _APP_CACHE_TS = time.monotonic()
    return found


def _resolve_macos_target(raw: str) -> tuple[list[str], str]:
    key = raw.strip().lower()
    apps = _discover_apps()
    # 1. Exact installed desktop/PWA bundle ALWAYS wins (e.g. downloaded YouTube.app)
    if key in apps:
        p = apps[key]
        return ["open", str(p)], p.stem
    # 2. Prefix match installed apps (e.g. "keynote" -> "Keynote Creator Studio")
    prefixed = [k for k in apps if k.startswith(key + " ")]
    if prefixed:
        p = apps[sorted(prefixed, key=len)[0]]
        return ["open", str(p)], p.stem
    # 3. Alias -> installed bundle or -a
    if key in _APP_ALIASES:
        alias = _APP_ALIASES[key]
        if alias.lower() in apps:
            return ["open", str(apps[alias.lower()])], alias
        return ["open", "-a", alias], alias
    # 4. Fuzzy match installed desktop apps
    close = difflib.get_close_matches(key, apps.keys(), n=1, cutoff=0.76)
    if close:
        p = apps[close[0]]
        return ["open", str(p)], p.stem
    # 4. Fallback web shortcut only when no desktop app matched
    if key in _WEB_SHORTCUTS:
        return ["open", _WEB_SHORTCUTS[key]], f"{key.title()} (web)"
    return ["open", "-a", raw], raw


def merge_prioritized_elements(
    ax_els: list[UIElement],
    dom_els: list[UIElement],
    max_total: int = 60,
) -> list[UIElement]:
    """Place live `[dom]` controls first, append non-overlapping AX controls, and renumber 1..N."""
    merged: list[UIElement] = list(dom_els)
    for ax in ax_els:
        if any(abs(ax.x - d.x) <= 18 and abs(ax.y - d.y) <= 18 for d in dom_els):
            continue
        merged.append(ax)
        if len(merged) >= max_total:
            break
    out = merged[:max_total]
    for idx, item in enumerate(out, start=1):
        item.id = idx
    return out


_GENERIC_GEO_WORDS = frozenset({
    "new", "old", "the", "and", "for", "city", "town", "road",
    "east", "west", "north", "south", "station", "airport", "terminal", "junction", "jn",
})
_CHROME_SKIP_LABELS = frozenset({
    "new tab", "tab overview", "show sidebar", "reload this page",
    "go back", "go forward", "share", "add page to reading list",
    "page menu", "smart search field", "tab group picker", "go down",
})


def match_dropdown_element(
    elements: list[UIElement],
    match_text: str,
    input_xy: Optional[tuple[int, int]] = None,
) -> Optional[UIElement]:
    """Pick the best autocomplete dropdown item matching `match_text` (excluding text inputs & browser chrome)."""
    import re as _re

    tokens = [t for t in _re.split(r"[^a-z0-9]+", match_text.lower()) if len(t) >= 2]
    if not tokens:
        return None
    specific_tokens = [t for t in tokens if len(t) >= 4 and t not in _GENERIC_GEO_WORDS]
    raw = match_text.lower().strip()
    best: Optional[UIElement] = None
    best_score = 0
    for el in elements:
        if el.role in {"AXTextField", "AXSearchField", "AXTextArea", "AXSecureTextField", "DOMInput", "password"}:
            continue
        if input_xy is not None and abs(el.x - input_xy[0]) <= 14 and abs(el.y - input_xy[1]) <= 14:
            continue
        if input_xy is not None and input_xy[1] >= 115 and el.y < 115:
            # Never confuse a web page autocomplete option with Safari/Chrome top tab/toolbar buttons
            continue
        lbl = (el.label or "").lower().strip()
        if not lbl or lbl in _CHROME_SKIP_LABELS:
            continue
        score = 0
        if lbl == raw:
            score += 100
        elif raw in lbl:
            score += 55
        lbl_words = [w for w in _re.split(r"[^a-z0-9]+", lbl) if w]
        matched_tokens = sum(1 for t in tokens if t in lbl)
        if matched_tokens == 0:
            continue
        # Reject single generic-word accidents like "New" from "New Delhi - NDLS" hitting "New Tab"
        if len(tokens) >= 2 and matched_tokens == 1 and specific_tokens:
            if not any(t in lbl for t in specific_tokens):
                continue
        word_start_hits = sum(1 for t in tokens if any(w == t or w.startswith(t) for w in lbl_words))
        score += matched_tokens * 15 + word_start_hits * 35
        if el.role in {"DOMOption", "AXRow", "AXMenuItem", "AXStaticText", "AXCell"}:
            score += 15
        if input_xy is not None:
            dy = el.y - input_xy[1]
            dx = abs(el.x - input_xy[0])
            if -10 <= dy <= 420 and dx <= 360:
                score += 25
            elif dy < -40 or dx > 520:
                score -= 25
        if score > best_score:
            best_score = score
            best = el
    return best


class MacOSAdapter:
    name = "macos"

    def __init__(self, preferred_apps: Optional[dict[str, str]] = None) -> None:
        self.preferred_apps: dict[str, str] = preferred_apps if preferred_apps is not None else {}
        self._vault: Any = None
        self._watchdog_manager: Any = None
        self._blackboard: Any = None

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

    def _ax_focused_title(self, pid: int) -> Optional[str]:
        AS = _ax()
        if not pid or not AS.AXIsProcessTrusted():
            return None
        ax_app = AS.AXUIElementCreateApplication(pid)
        win = _ax_attr(AS, ax_app, AS.kAXFocusedWindowAttribute)
        if win is None:
            return None
        t = _ax_attr(AS, win, AS.kAXTitleAttribute)
        return str(t) if t is not None else None

    def active_window(self) -> WindowInfo:
        """Live frontmost window via Quartz (never caches stale NSWorkspace state)."""
        try:
            Q = _quartz()
            wins = Q.CGWindowListCopyWindowInfo(
                Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                Q.kCGNullWindowID,
            ) or []
            for w in wins:
                if int(w.get("kCGWindowLayer", 99)) != 0:
                    continue
                owner = str(w.get("kCGWindowOwnerName") or "").strip()
                pid = int(w.get("kCGWindowOwnerPID") or 0)
                if not owner or owner in _OVERLAY_OWNERS or pid <= 0:
                    continue
                title = str(w.get("kCGWindowName") or "").strip() or self._ax_focused_title(pid)
                return WindowInfo(app_name=owner, pid=pid, title=title)
        except Exception:
            pass

        from AppKit import NSWorkspace  # type: ignore

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        name = str(app.localizedName()) if app else None
        pid = int(app.processIdentifier()) if app else None
        if name in _OVERLAY_OWNERS:
            return WindowInfo(app_name=None, pid=None, title=None)
        title = self._ax_focused_title(pid) if pid is not None else None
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

    def _collect_elements(
        self,
        max_items: int = 75,
        max_depth: int = 8,
        info: Optional[WindowInfo] = None,
        screen_size: Optional[tuple[int, int]] = None,
    ) -> list[UIElement]:
        AS = _ax()
        if not AS.AXIsProcessTrusted():
            return []
        info = info or self.active_window()
        if info.pid is None:
            return []
        ax_app = AS.AXUIElementCreateApplication(info.pid)
        app_low = (info.app_name or "").lower()
        if any(b in app_low for b in _BROWSER_APP_HINTS):
            # Prompt WebKit / Chromium lazily-populated web Accessibility trees to materialize DOM controls
            try:
                AS.AXUIElementSetAttributeValue(ax_app, "AXEnhancedUserInterface", True)
                AS.AXUIElementSetAttributeValue(ax_app, "AXManualAccessibility", True)
            except Exception:
                pass
        root = _ax_attr(AS, ax_app, AS.kAXFocusedWindowAttribute) or ax_app
        sw, sh = screen_size or self.logical_screen_size()
        raw_items: list[tuple[int, UIElement]] = []
        is_browser = any(h in (info.app_name or "").lower() for h in _BROWSER_APP_HINTS)

        def visit(el: Any, depth: int, in_web_area: bool = False, in_prio_box: bool = False) -> None:
            depth_cap = max(max_depth, 22) if in_web_area else max(max_depth, 10)
            if len(raw_items) >= max_items + 25 or depth > depth_cap:
                return
            role = str(_ax_attr(AS, el, AS.kAXRoleAttribute) or "")
            subrole = str(_ax_attr(AS, el, "AXSubrole") or "")
            now_in_web = in_web_area or (role == "AXWebArea")
            now_prio = in_prio_box or role in {"AXList", "AXMenu", "AXSheet", "AXDialog"} or "Dialog" in subrole
            label_raw = (
                _ax_attr(AS, el, AS.kAXTitleAttribute)
                or _ax_attr(AS, el, AS.kAXDescriptionAttribute)
                or _ax_attr(AS, el, "AXPlaceholderValue")
            )
            label = str(label_raw).strip() if label_raw else ""
            val_raw = _ax_attr(AS, el, AS.kAXValueAttribute)
            val = str(val_raw).strip() if isinstance(val_raw, (str, int, float)) and str(val_raw).strip() else None
            if not label and role == "AXStaticText" and val:
                label = val[:80]
            # Keep short non-prose AXStaticText in web pages (SPA click-to-open fields like 'From', 'To', dates & suggestions)
            # at priority 2, while browser chrome becomes 3 so page labels stay visible even without DOM JS.
            is_short_web_text = False
            skip_web_noise = False
            if now_in_web and role == "AXStaticText" and not now_prio:
                is_short_web_text = (
                    2 <= len(label) <= 48
                    and not label.endswith(".")
                )
                skip_web_noise = not is_short_web_text
            if (
                not skip_web_noise
                and role in _INTERACTIVE_ROLES
                and (label or role in {"AXTextField", "AXSearchField", "AXTextArea", "AXComboBox", "AXImage", "AXCell", "AXSecureTextField"})
            ):
                rect = _ax_rect(AS, el)
                if rect is not None:
                    cx, cy, w, h = rect
                    if is_short_web_text and (w > 380 or h > 52 or cy < 115):
                        rect = None
                if rect is not None:
                    cx, cy, w, h = rect
                    if 0 <= cx <= sw and 0 <= cy <= sh:
                        # Priority: 0 = modal/dropdown list item, 1 = interactive web control, 2 = short web label, 3 = browser chrome
                        if now_prio:
                            prio = 0
                        elif is_short_web_text:
                            prio = 2
                        elif now_in_web or not is_browser:
                            prio = 1
                        else:
                            prio = 3
                        raw_items.append((
                            prio,
                            UIElement(
                                id=0,
                                role=role,
                                label=(label or role)[:80],
                                x=cx, y=cy, width=w, height=h,
                                value=val[:60] if val and role != "AXSecureTextField" else None,
                            ),
                        ))
            child_cap = 90 if now_in_web else 60
            for child in (_ax_attr(AS, el, AS.kAXChildrenAttribute) or [])[:child_cap]:
                if len(raw_items) >= max_items + 25:
                    break
                visit(child, depth + 1, now_in_web, now_prio)

        visit(root, 0, False, False)
        raw_items.sort(key=lambda pair: pair[0])
        out: list[UIElement] = []
        for idx, (_prio, item) in enumerate(raw_items[:max_items], start=1):
            item.id = idx
            out.append(item)
        return out

    def _capture_screenshot_b64(self) -> tuple[Optional[str], Optional[str]]:
        global _SCREEN_RECORDING_REQUESTED
        try:
            Q = _quartz()
            if hasattr(Q, "CGPreflightScreenCaptureAccess") and not Q.CGPreflightScreenCaptureAccess():
                if not _SCREEN_RECORDING_REQUESTED and hasattr(Q, "CGRequestScreenCaptureAccess"):
                    _SCREEN_RECORDING_REQUESTED = True
                    Q.CGRequestScreenCaptureAccess()
                return None, "Screen Recording permission missing (System Settings > Privacy & Security > Screen Recording)"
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
                ["/usr/bin/sips", "-Z", "1024", "-s", "formatOptions", "54", str(path)],
                capture_output=True, timeout=4, check=False,
            )
            return base64.b64encode(path.read_bytes()).decode("ascii"), None
        except Exception as e:
            return None, str(e)
        finally:
            path.unlink(missing_ok=True)

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        from .browser_bridge import active_browser_domain, extract_browser_dom_elements, is_browser_app
        from .som import detect_visual_candidates, render_som_jpeg

        sw, sh = self.logical_screen_size()
        win = self.active_window()
        in_browser = is_browser_app(win.app_name)
        if include_screenshot:
            with ThreadPoolExecutor(max_workers=4) as pool:
                fut_el = pool.submit(self._collect_elements, 55, 8, win, (sw, sh))
                fut_dom = pool.submit(extract_browser_dom_elements, win.app_name, 101) if in_browser else None
                fut_host = pool.submit(active_browser_domain, win.app_name) if in_browser else None
                fut_shot = pool.submit(self._capture_screenshot_b64)
                elements = fut_el.result()
                dom_els = fut_dom.result() if fut_dom is not None else []
                if fut_host is not None and not win.domain:
                    win.domain = fut_host.result()
                raw_b64, err = fut_shot.result()
        else:
            elements = self._collect_elements(info=win, screen_size=(sw, sh))
            dom_els = extract_browser_dom_elements(win.app_name, 101) if in_browser else []
            if in_browser and not win.domain:
                win.domain = active_browser_domain(win.app_name)
            raw_b64, err = None, None

        if dom_els:
            elements = merge_prioritized_elements(elements, dom_els, max_total=60)

        annotated_b64 = raw_b64
        if raw_b64:
            if not elements:
                elements = detect_visual_candidates(raw_b64, sw, sh, start_id=1, max_boxes=22)
            try:
                annotated_b64 = render_som_jpeg(raw_b64, elements, sw, sh)
            except Exception:
                annotated_b64 = raw_b64

        return ScreenState(
            window=win,
            screen_width=sw,
            screen_height=sh,
            elements=elements,
            screenshot_jpeg_b64=annotated_b64,
            raw_screenshot_jpeg_b64=raw_b64,
            screenshot_error=err,
        )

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
        # iPhone Mirroring often drops CGEventKeyboardSetUnicodeString(keycode=0);
        # use real virtual keycodes for ASCII or clipboard paste for Unicode/emoji.
        front_app = (self.active_window().app_name or "").lower()
        if "iphone mirroring" in front_app:
            if all(ch.lower() in _KEYCODES or ch == " " for ch in text):
                for ch in text:
                    if ch == " ":
                        self._key_press("space")
                    elif ch.isupper():
                        self._key_press(ch.lower(), ["shift"])
                    else:
                        self._key_press(ch)
                    time.sleep(0.018)
                return
            subprocess.run(["pbcopy"], input=text, text=True, timeout=3, check=False)
            time.sleep(0.05)
            self._key_press("v", ["cmd"])
            return

        # Chunk into 16 UTF-16 code units per event for universal macOS app compatibility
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

    def _select_autocomplete(self, a: dict[str, Any], query: str, select_option: str) -> str:
        from .browser_bridge import click_matching_dom_option, perform_browser_dom_action

        app_name = self.active_window().app_name
        typed_via_dom = False
        if a.get("dom_id") is not None:
            try:
                perform_browser_dom_action(
                    app_name,
                    dom_id=int(a["dom_id"]),
                    action="type",
                    text=query,
                    clear=True,
                    submit=False,
                )
                typed_via_dom = True
            except Exception:
                typed_via_dom = False

        input_xy: Optional[tuple[int, int]] = None
        if a.get("x") is not None and a.get("y") is not None:
            input_xy = (int(a["x"]), int(a["y"]))

        if not typed_via_dom:
            if input_xy is not None:
                self._mouse_click(input_xy[0], input_xy[1], clicks=1)
                time.sleep(0.24)
            self._key_press("a", ["cmd"])
            time.sleep(0.04)
            self._key_press("backspace")
            time.sleep(0.05)
            self._type_unicode(query)

        # Wait for AJAX autocomplete suggestions to populate (~650ms)
        time.sleep(0.65)

        dom_picked = click_matching_dom_option(app_name, select_option)
        if dom_picked:
            return f"selected autocomplete {dom_picked!r}"

        if select_option != query:
            dom_picked_q = click_matching_dom_option(app_name, query)
            if dom_picked_q:
                return f"selected autocomplete {dom_picked_q!r}"

        # Fallback: inspect live AX tree (works in Safari even without AppleScript JS!)
        try:
            ax_els = self._collect_elements(max_items=70, max_depth=14)
            cand = match_dropdown_element(ax_els, select_option, input_xy=input_xy)
            if cand is None and select_option != query:
                cand = match_dropdown_element(ax_els, query, input_xy=input_xy)
            if cand is not None:
                self._mouse_click(cand.x, cand.y, clicks=1)
                return f"selected autocomplete {cand.label!r} @({cand.x},{cand.y})"
        except Exception:
            pass

        # Final keyboard fallback: select first dropdown option via Down + Return
        self._key_press("down")
        time.sleep(0.12)
        self._key_press("return")
        return f"typed {query!r} + selected top dropdown option"

    def _open_url_in_target_browser(self, url: str, requested_app: str = "") -> None:
        """Open `url` in `requested_app` (if given), or the current active browser, else macOS default."""
        from .browser_bridge import extract_browser_dom_elements, is_browser_app

        req_app = requested_app.strip()
        cur_app = self.active_window().app_name or ""
        target_browser = req_app or (cur_app if is_browser_app(cur_app) else "")
        if target_browser and is_browser_app(target_browser):
            cmd, _ = _resolve_macos_target(target_browser)
            if len(cmd) >= 3 and cmd[0] == "open" and cmd[1] == "-a":
                open_cmd = ["open", "-a", cmd[2], url]
            elif len(cmd) >= 2 and cmd[0] == "open" and cmd[1].endswith(".app"):
                open_cmd = ["open", "-a", cmd[1], url]
            else:
                open_cmd = ["open", "-a", target_browser, url]
        else:
            open_cmd = ["open", url]
        subprocess.run(open_cmd, check=True, timeout=10)
        time.sleep(0.55)
        deadline = time.monotonic() + 1.45
        while time.monotonic() < deadline:
            w = self.active_window()
            if is_browser_app(w.app_name) and len(extract_browser_dom_elements(w.app_name, 1)) >= 2:
                break
            time.sleep(0.25)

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
                resolved = Path(pref).stem
            else:
                cmd, resolved = _resolve_macos_target(app)
                subprocess.run(cmd, check=True, timeout=10)
            # Poll up to 2.2s until the target window actually becomes foreground
            deadline = time.monotonic() + 2.2
            while time.monotonic() < deadline:
                cur = (self.active_window().app_name or "").lower()
                if resolved.lower().split()[0] in cur or app.lower().split()[0] in cur:
                    break
                time.sleep(0.2)
            return f"opened {resolved}"
        if k == "app.quit":
            app = str(a.get("app", "")).strip()
            if not app or "/" in app:
                raise ValueError("app.quit requires a plain application name")
            _cmd, resolved = _resolve_macos_target(app)
            esc = resolved.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e", f'if application "{esc}" is running then tell application "{esc}" to quit'],
                capture_output=True, text=True, timeout=6, check=False,
            )
            return f"quit {resolved}"
        if k == "url.open":
            url = str(a.get("url", "")).strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("url.open requires http(s) URL")
            self._open_url_in_target_browser(url, requested_app=str(a.get("app") or ""))
            return f"opened {url}"
        if k == "web.search":
            from .web_atlas import build_direct_search_url

            site = str(a.get("site", "youtube")).strip().lower()
            query = str(a.get("query", "")).strip()
            if not query:
                raise ValueError("web.search requires query")
            q = urllib.parse.quote_plus(query)
            atlas_url = build_direct_search_url(site, query)
            if atlas_url and site not in {"youtube", "google"}:
                url = atlas_url
            elif "google" in site and "flight" not in site:
                url = f"https://www.google.com/search?q={q}"
            elif atlas_url:
                url = atlas_url
            else:
                url = f"https://www.youtube.com/results?search_query={q}"
            self._open_url_in_target_browser(url, requested_app=str(a.get("app") or ""))
            time.sleep(0.65)
            return f"searched {query!r} on {site}"
        if k == "media.play":
            from .media import resolve_youtube_watch_url

            query = str(a.get("query", "")).strip()
            if not query:
                raise ValueError("media.play requires query")
            sort_recent = bool(a.get("sort_recent", False))
            watch_url, title = resolve_youtube_watch_url(query, sort_recent=sort_recent)
            subprocess.run(["open", watch_url], check=True, timeout=10)
            return f"playing {title!r} ({watch_url})" if title else f"opened {watch_url}"
        if k == "content.research_draft":
            from .research import fetch_recent_topic_snippets, synthesize_platform_draft

            topic = str(a.get("query", "")).strip()
            if not topic:
                raise ValueError("content.research_draft requires query/topic")
            platform = str(a.get("platform", "linkedin")).strip().lower()
            snippets = fetch_recent_topic_snippets(topic, max_items=5)
            draft = synthesize_platform_draft(topic, platform=platform, snippets=snippets)
            subprocess.run(["pbcopy"], input=draft, text=True, timeout=3, check=True)
            preview = draft.replace("\n", " ")[:160]
            return f"drafted {len(draft)} chars for {platform} & copied to clipboard: {preview}"
        if k == "presentation.create":
            from .presentations import create_and_open_presentation

            topic = str(a.get("query") or a.get("topic") or "").strip()
            if not topic:
                raise ValueError("presentation.create requires topic")
            slide_count = int(a.get("slide_count") or 4)
            out_path, total, title = create_and_open_presentation(topic, slide_count=slide_count)
            return f"created & opened {total}-slide PPT {title!r} at {out_path}"
        if k == "document.create_docx":
            from .documents import create_and_open_docx

            topic = str(a.get("query") or a.get("topic") or "").strip()
            if not topic:
                raise ValueError("document.create_docx requires topic")
            out_path, title = create_and_open_docx(topic)
            return f"created & opened Word report {title!r} at {out_path}"
        if k == "spreadsheet.create_xlsx":
            from .documents import create_and_open_xlsx

            topic = str(a.get("query") or a.get("topic") or "").strip()
            if not topic:
                raise ValueError("spreadsheet.create_xlsx requires topic")
            out_path, nrows, title = create_and_open_xlsx(topic)
            return f"created & opened Excel sheet {title!r} ({nrows} rows) at {out_path}"
        if k == "pdf.extract_text":
            from .documents import extract_pdf_document

            target = str(a.get("path") or a.get("query") or "").strip()
            info = extract_pdf_document(target)
            return f"extracted {info['pages']} pages from {info['name']}: {info['preview']}"
        if k == "mail.triage":
            from .mail_triage import run_mail_triage

            bb = self._blackboard
            res = run_mail_triage(
                platform=str(a.get("platform") or "auto"),
                query=str(a.get("query") or ""),
                draft_replies=bool(a.get("draft_replies", True)),
                reply_instruction=str(action.text or ""),
                save_apple_drafts=bool(a.get("save_drafts", False)),
                blackboard=bb,
            )
            return res["summary_text"][:1100]
        if k == "watchdog.create":
            from ..security.vault import AdminVault
            from ..watchdog import WatchdogManager

            goal_txt = str(a.get("goal") or a.get("query") or action.target_label or "").strip()
            if not goal_txt:
                raise ValueError("watchdog.create requires goal/query")
            mgr = self._watchdog_manager
            if mgr is None:
                v = self._vault or AdminVault()
                mgr = WatchdogManager(v, scheduler=None, blackboard=self._blackboard)
            iv = a.get("interval_minutes")
            wd = mgr.add_watchdog(goal_txt, interval_minutes=int(iv) if iv is not None else None)
            mins = max(1, round(int(wd["interval_seconds"]) / 60))
            return f"created watchdog {wd['id']} ({wd['label']}, every {mins}m)"
        if k == "watchdog.list":
            from ..security.vault import AdminVault

            v = self._vault or AdminVault()
            items = v.get_watchdogs()
            if not items:
                return "no scheduled watchdogs active"
            lines = [
                f"{w['id']}: {w['label']} (every {max(1, round(int(w.get('interval_seconds', 900)) / 60))}m, runs={w.get('run_count', 0)}, last={w.get('last_result', 'pending')})"
                for w in items[:8]
            ]
            return " | ".join(lines)
        if k == "watchdog.delete":
            from ..security.vault import AdminVault

            wid = str(a.get("id") or a.get("query") or action.target_label or "").strip()
            v = self._vault or AdminVault()
            ok = False
            if wid:
                ok = v.delete_watchdog(wid)
                if not ok:
                    for w in v.get_watchdogs():
                        if wid.lower() in str(w.get("label") or "").lower() or wid.lower() in str(w.get("goal") or "").lower():
                            ok = v.delete_watchdog(str(w["id"]))
                            if ok:
                                wid = str(w["id"])
                                break
            return f"removed watchdog {wid}" if ok else f"watchdog {wid!r} not found"
        if k == "vault.save_fact":
            from ..security.vault import AdminVault

            fk = str(a.get("fact_key") or "").strip()
            fv = str(action.text or a.get("text") or "").strip()
            if not fk or not fv:
                raise ValueError("vault.save_fact requires fact_key and text value")
            v = self._vault or AdminVault()
            facts = v.update_personal_facts({fk: fv})
            return f"saved encrypted vault fact {fk!r} ({len(facts)} total)"
        if k == "vault.autofill":
            from ..security.vault import AdminVault
            from .vault_autofill import match_ax_elements_to_facts, try_browser_dom_autofill

            v = self._vault or AdminVault()
            facts = v.get_personal_facts()
            if not facts:
                return "no personal facts in ~/.dot/vault.enc — add them in Dot Studio (6. Brain & Tasks) or say 'remember my email is ...'"
            overwrite = bool(a.get("overwrite", False))
            win = self.active_window()
            dom_res = try_browser_dom_autofill(win.app_name, facts, overwrite=overwrite)
            if dom_res is not None:
                filled = list(dom_res.get("filled") or [])
                skipped = list(dom_res.get("skipped") or [])
                if filled:
                    return f"autofilled {len(filled)} fields from Vault: {', '.join(filled[:10])}"
                if skipped:
                    return f"matching form fields already populated ({', '.join(skipped[:6])})"
            # Native AX fallback (Safari without JS, desktop apps, PDFs)
            ax_els = self._collect_elements(max_items=60, max_depth=12)
            pairs = match_ax_elements_to_facts(ax_els, facts, overwrite=overwrite)
            filled_ax: list[str] = []
            for el, fkey, fval in pairs[:12]:
                self._mouse_click(el.x, el.y, clicks=1)
                time.sleep(0.08)
                self._type_unicode(fval)
                time.sleep(0.06)
                filled_ax.append(fkey)
            if filled_ax:
                return f"autofilled {len(filled_ax)} AX fields from Vault: {', '.join(filled_ax)}"
            return "no empty matching form fields found on screen for saved Vault facts"
        if k == "web.deep_research":
            from .web_engine import parallel_web_research

            res = parallel_web_research(str(a.get("query") or ""))
            return f"researched {res['query']!r} ({res['pages_read']} pages, {res['news_count']} news, {res['tables_found']} tables saved to Blackboard): {res['compiled_text'][:260]}"
        if k == "web.extract_page":
            from .web_engine import extract_url_content

            res = extract_url_content(str(a.get("url") or ""))
            return f"extracted {res['title']!r} ({len(res['tables'])} tables): {res['text'][:260]}"
        if k == "calendar.create_event":
            from .macos_bridges import create_calendar_event

            return create_calendar_event(
                str(a.get("title") or a.get("query") or ""),
                start_iso=a.get("start_iso"),
                duration_minutes=int(a.get("duration_minutes") or 60),
                notes=str(action.text or a.get("notes") or ""),
            )
        if k == "reminder.create":
            from .macos_bridges import create_reminder

            return create_reminder(str(a.get("title") or a.get("query") or ""), notes=str(action.text or a.get("notes") or ""))
        if k == "notes.create":
            from .macos_bridges import create_apple_note

            return create_apple_note(str(a.get("title") or a.get("query") or "Dot Note"), str(action.text or a.get("body") or ""))
        if k == "contacts.search":
            from .macos_bridges import search_contacts

            return search_contacts(str(a.get("query") or ""))
        if k == "shortcuts.run":
            from .macos_bridges import run_macos_shortcut

            return run_macos_shortcut(str(a.get("name") or a.get("query") or ""), input_text=action.text)
        if k == "browser.switch_tab":
            from .browser_bridge import switch_browser_tab

            query = str(a.get("tab_query") or a.get("query") or "").strip()
            if not query:
                raise ValueError("browser.switch_tab requires tab_query")
            res = switch_browser_tab(self.active_window().app_name, query)
            if res:
                return res
            # AX fallback across tab radio/button items in active window
            q_low = [w for w in query.lower().split() if w not in {"tab", "open", "the", "to"}]
            for el in self._collect_elements(max_items=60, max_depth=8):
                lbl = el.label.lower()
                if el.role in {"AXRadioButton", "AXTab", "AXButton"} and q_low and all(w in lbl for w in q_low):
                    self._mouse_click(el.x, el.y, clicks=1)
                    return f"clicked tab {el.label!r} @({el.x},{el.y})"
            raise RuntimeError(f"No matching open browser tab found for {query!r}")
        if k == "social.compose":
            platform = str(a.get("platform", "linkedin")).strip().lower()
            txt = action.text if action.text is not None else str(a.get("text", "")).strip()
            if txt:
                subprocess.run(["pbcopy"], input=txt, text=True, timeout=3, check=True)
            if platform in {"x", "twitter"}:
                url = "https://x.com/compose/post"
            else:
                url = "https://www.linkedin.com/feed/?shareActive=true"
            subprocess.run(["open", url], check=True, timeout=10)
            time.sleep(2.4)
            self._key_press("v", ["cmd"])
            return f"opened {platform} composer and pasted draft (awaiting Tier 2 approval before posting)"
        if k == "browser.play_first":
            return self._browser_play_first()
        if k == "photos.select_first":
            return self._photos_select_first()
        if k == "photos.share":
            return self._photos_share(str(a.get("method", "airdrop")))
        if k == "system.open_settings":
            pane = str(a.get("pane", "screen_recording")).strip().lower()
            urls = {
                "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
                "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
            }
            subprocess.run(["open", urls.get(pane, urls["screen_recording"])], check=True, timeout=6)
            return f"opened System Settings ({pane})"
        if k == "browser.dom_click":
            from .browser_bridge import perform_browser_dom_action

            try:
                return perform_browser_dom_action(self.active_window().app_name, dom_id=int(a["dom_id"]), action="click")
            except Exception:
                if a.get("x") is not None and a.get("y") is not None:
                    self._mouse_click(int(a["x"]), int(a["y"]), clicks=1)
                    return f"click @({int(a['x'])},{int(a['y'])})"
                raise
        if k == "browser.dom_type":
            from .browser_bridge import perform_browser_dom_action

            txt = action.text if action.text is not None else str(a.get("text", ""))
            try:
                return perform_browser_dom_action(
                    self.active_window().app_name,
                    dom_id=int(a["dom_id"]),
                    action="type",
                    text=txt,
                    clear=bool(a.get("clear", False)),
                    submit=bool(a.get("submit", False)),
                )
            except Exception:
                if a.get("x") is not None and a.get("y") is not None:
                    self._mouse_click(int(a["x"]), int(a["y"]), clicks=1)
                    time.sleep(0.14)
                    if a.get("clear"):
                        self._key_press("a", ["cmd"])
                        time.sleep(0.04)
                        self._key_press("backspace")
                        time.sleep(0.04)
                    if txt:
                        self._type_unicode(txt)
                    if a.get("submit"):
                        time.sleep(0.22)
                        self._key_press("return")
                    return f"typed {len(txt)} chars" + (" + Return" if a.get("submit") else "")
                raise
        if k == "browser.select_autocomplete":
            txt = (action.text if action.text is not None else str(a.get("text", ""))).strip()
            opt = str(a.get("select_option") or txt).strip()
            if not txt:
                raise ValueError("browser.select_autocomplete requires text")
            return self._select_autocomplete(a, txt, opt)
        if k in {"click", "double_click", "right_click"}:
            if k == "click" and a.get("dom_id") is not None:
                from .browser_bridge import perform_browser_dom_action

                try:
                    return perform_browser_dom_action(self.active_window().app_name, dom_id=int(a["dom_id"]), action="click")
                except Exception:
                    pass  # Fall back cleanly to Quartz mouse click below
            x, y = int(a["x"]), int(a["y"])
            clicks = 2 if k == "double_click" else int(a.get("clicks", 1))
            btn = "right" if k == "right_click" else str(a.get("button", "left"))
            self._mouse_click(x, y, button=btn, clicks=clicks)
            return f"{k} @({x},{y})"
        if k == "type.text":
            if a.get("dom_id") is not None:
                from .browser_bridge import perform_browser_dom_action

                txt = action.text if action.text is not None else str(a.get("text", ""))
                try:
                    return perform_browser_dom_action(
                        self.active_window().app_name,
                        dom_id=int(a["dom_id"]),
                        action="type",
                        text=txt,
                        clear=bool(a.get("clear", False)),
                        submit=bool(a.get("submit", False)),
                    )
                except Exception:
                    pass  # Fall back cleanly to Quartz click + typing below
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
                time.sleep(0.22)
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
            secs = max(0.1, min(float(a.get("seconds", 1.0)), 8.0))
            time.sleep(secs)
            return f"waited {secs:.1f}s"
        if k == "file.search":
            return self._file_search(str(a.get("query", "")), a.get("folder"))
        if k == "file.read":
            return self._file_read(str(a.get("path", "") or a.get("query", "")))
        if k == "file.write":
            txt = action.text if action.text is not None else str(a.get("text", ""))
            return self._file_write(str(a.get("path", "")), txt)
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
    _YT_NAV_SKIP = frozenset({
        "home", "shorts", "subscriptions", "you", "history", "watch later",
        "liked videos", "playlists", "downloads", "settings", "sign in",
        "skip navigation", "create", "notifications", "filters", "youtube home",
        "trending", "music", "gaming", "news", "sports", "courses", "podcasts",
        "your videos", "your clips", "report history", "help", "send feedback",
    })

    @classmethod
    def _pick_first_video_element(
        cls, elements: list[UIElement], screen_width: int, screen_height: int
    ) -> Optional[UIElement]:
        """Select the first real video link or thumbnail in the main content area (never the sidebar)."""
        min_x = max(240, int(screen_width * 0.17))
        min_y = 180
        candidates: list[UIElement] = []
        for e in elements:
            if e.x < min_x or e.y < min_y or e.y > screen_height - 40:
                continue
            low = e.label.strip().lower()
            if low in cls._YT_NAV_SKIP:
                continue
            if e.role == "AXLink" and len(e.label.strip()) >= 12:
                candidates.append(e)
            elif e.role == "AXImage" and e.width >= 180 and e.height >= 100:
                candidates.append(e)
        if not candidates:
            return None
        # Prefer top-most video result in main content column
        candidates.sort(key=lambda el: (el.y // 40, el.x))
        return candidates[0]

    def _browser_play_first(self) -> str:
        """Click/open the first video result in Chrome or Safari, or via AX content-area fallback."""
        front = (self.active_window().app_name or "").lower()
        js = (
            "(function(){var a=document.querySelector('ytd-video-renderer a#video-title, a#video-title-link, a[href*=\"/watch?v=\"]');"
            "if(a){a.click();return a.innerText||a.href;}return '';})()"
        )
        if "chrome" in front:
            r = subprocess.run(
                ["osascript", "-e", f'tell application "Google Chrome" to execute active tab of front window javascript "{js.replace(chr(34), chr(92)+chr(34))}"'],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if r.returncode == 0 and r.stdout.strip():
                return f"playing: {r.stdout.strip()[:80]}"
        elif "safari" in front:
            r = subprocess.run(
                ["osascript", "-e", f'tell application "Safari" to do JavaScript "{js.replace(chr(34), chr(92)+chr(34))}" in front document'],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if r.returncode == 0 and r.stdout.strip():
                return f"playing: {r.stdout.strip()[:80]}"
        # Fallback: inspect deeper AX tree in main content column (skipping left sidebar)
        sw, sh = self.logical_screen_size()
        els = self._collect_elements(max_items=120, max_depth=14, screen_size=(sw, sh))
        target = self._pick_first_video_element(els, sw, sh)
        if target is not None:
            self._mouse_click(target.x, target.y, clicks=1)
            return f"clicked video {target.label[:60]}"
        # Safe main-content fallback well right of YouTube's 240px sidebar
        self._mouse_click(int(sw * 0.38), int(sh * 0.36), clicks=1)
        return "clicked first video area"

    def _photos_select_first(self) -> str:
        subprocess.run(["open", "-a", "Photos"], check=True, timeout=8)
        time.sleep(1.0)
        els = self._collect_elements(max_items=60, max_depth=8)
        for e in els:
            if e.role in {"AXImage", "AXCell"} and e.width >= 40 and e.height >= 40 and e.y > 110:
                self._mouse_click(e.x, e.y, clicks=1)
                return f"selected photo @({e.x},{e.y})"
        sw, sh = self.logical_screen_size()
        self._mouse_click(int(sw * 0.25), int(sh * 0.28), clicks=1)
        return "selected first photo slot"

    def _photos_share(self, method: str = "airdrop") -> str:
        subprocess.run(["open", "-a", "Photos"], check=True, timeout=8)
        time.sleep(0.6)
        # Click Share button in Photos toolbar via AX, or File > Share menu
        els = self._collect_elements(max_items=65, max_depth=8)
        for e in els:
            if "share" in e.label.lower() and e.role in {"AXButton", "AXMenuButton"}:
                self._mouse_click(e.x, e.y, clicks=1)
                time.sleep(0.5)
                break
        else:
            # Menu bar fallback via System Events
            subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to tell process "Photos" to click menu item "AirDrop" of menu 1 of menu item "Share" of menu "File" of menu bar 1'],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return f"opened Photos Share ({method})"
        if "airdrop" in method.lower():
            els2 = self._collect_elements(max_items=50, max_depth=8)
            for e in els2:
                if "airdrop" in e.label.lower():
                    self._mouse_click(e.x, e.y, clicks=1)
                    return "opened AirDrop share sheet"
        return f"opened Share menu ({method})"

    def _safe_home_target(self, raw_path: str) -> Path:
        p = Path(raw_path).expanduser().resolve()
        home = Path.home().resolve()
        if p != home and home not in p.parents:
            raise ValueError(f"path must be inside {home}: {p}")
        return p

    def _safe_home_path(self, raw_path: str) -> Path:
        p = self._safe_home_target(raw_path)
        if not p.exists():
            raise FileNotFoundError(str(p))
        return p

    def _file_read(self, raw_path_or_query: str) -> str:
        raw = raw_path_or_query.strip()
        if not raw:
            raise ValueError("file.read requires path")
        cand = Path(raw).expanduser()
        if cand.is_file():
            p = self._safe_home_path(str(cand))
        else:
            found = self._file_search(raw)
            first = found.splitlines()[0].strip() if found and not found.startswith("no files") else ""
            if not first:
                raise FileNotFoundError(f"No file matching {raw!r} inside home directory")
            p = self._safe_home_path(first)
        text = p.read_text(encoding="utf-8", errors="replace")[:12_000]
        try:
            from ..blackboard import GLOBAL_BLACKBOARD

            GLOBAL_BLACKBOARD.put(kind="file", title=f"Read: {p.name}", content=text, metadata={"path": str(p)})
        except Exception:
            pass
        return f"read {p} ({len(text)} chars):\n{text[:3000]}"

    def _file_write(self, raw_path: str, content: str) -> str:
        if not raw_path.strip():
            raise ValueError("file.write requires path")
        p = self._safe_home_target(raw_path.strip())
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        try:
            from ..blackboard import GLOBAL_BLACKBOARD

            GLOBAL_BLACKBOARD.put(kind="file", title=f"Wrote: {p.name}", content=content[:2000], metadata={"path": str(p)})
        except Exception:
            pass
        return f"wrote {len(content)} chars to {p}"

    _SEARCH_SKIP_DIRS = frozenset({
        "Library", "Applications", "Movies", "Music", "Pictures", "Public",
        "node_modules", ".venv", "venv", "target", ".git", "__pycache__", "dist", "build",
    })

    def _fast_walk_matches(self, roots: list[Path], query_low: str, max_depth: int = 4) -> list[Path]:
        hits: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            stack: list[tuple[Path, int]] = [(root, 0)]
            while stack and len(hits) < 20:
                cur, depth = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            name = entry.name
                            if name.startswith(".") or name in self._SEARCH_SKIP_DIRS:
                                continue
                            if entry.is_file(follow_symlinks=False):
                                if not query_low or query_low in name.lower():
                                    hits.append(Path(entry.path))
                            elif depth < max_depth and entry.is_dir(follow_symlinks=False):
                                stack.append((Path(entry.path), depth + 1))
                except OSError:
                    continue
        return hits

    def _file_search(self, query: str, folder: Optional[str] = None) -> str:
        q = query.strip().replace("'", "").replace('"', "")
        home = Path.home()
        roots = [home / "Desktop", home / "Documents", home / "Downloads", home]
        if folder:
            cand = (home / folder.strip("/")).resolve()
            if cand.exists() and home.resolve() in cand.parents:
                roots = [cand]
        matches: list[Path] = []
        # 1. Fast Spotlight index lookup across home directory (catches ~/Test/marks.csv too!)
        if q:
            try:
                r = subprocess.run(
                    ["mdfind", "-onlyin", str(roots[0] if folder else home), f"kMDItemDisplayName == '*{q}*'cd"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                for line in r.stdout.splitlines():
                    p = Path(line.strip())
                    if p.is_file() and not any(part in self._SEARCH_SKIP_DIRS for part in p.parts):
                        matches.append(p)
            except Exception:
                pass
        # 2. Fast depth-bounded filesystem walk fallback (finds newly created folders before Spotlight indexes!)
        if not matches:
            walk_roots = roots if folder else [home / "Desktop", home / "Documents", home / "Downloads", home]
            matches.extend(self._fast_walk_matches(walk_roots, q.lower(), max_depth=3 if not folder else 4))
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
