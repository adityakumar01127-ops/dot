"""macOS adapter: NSWorkspace for the frontmost app, AXUIElement for window/tree.

Requires the optional ``macos`` extra (pyobjc). Accessibility permission is
checked with AXIsProcessTrusted and surfaced as PermissionMissing.
"""
from __future__ import annotations

import subprocess
from typing import Any, Optional

from ..errors import PermissionMissing
from ..safety.tiers import ActionSpec
from .base import UINode, WindowInfo


def _ax():
    try:
        import ApplicationServices as AS  # type: ignore
    except ImportError as e:  # pragma: no cover - depends on extra
        raise RuntimeError("pyobjc not installed: run `uv sync --extra macos`") from e
    return AS


def _ax_attr(AS: Any, element: Any, attr: str) -> Optional[Any]:
    err, value = AS.AXUIElementCopyAttributeValue(element, attr, None)
    return value if err == 0 else None


class MacOSAdapter:
    name = "macos"

    def permissions(self) -> dict[str, bool]:
        try:
            AS = _ax()
        except RuntimeError:
            return {"accessibility": False}
        return {"accessibility": bool(AS.AXIsProcessTrusted())}

    def _require_ax(self):
        AS = _ax()
        if not AS.AXIsProcessTrusted():
            raise PermissionMissing("accessibility", "AXIsProcessTrusted() returned false")
        return AS

    def active_window(self) -> WindowInfo:
        try:
            from AppKit import NSWorkspace  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("pyobjc not installed: run `uv sync --extra macos`") from e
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

    def perform(self, action: ActionSpec) -> str:
        if action.args.get("dry_run"):
            return f"dry-run ok: {action.kind}"
        if action.kind == "app.open":
            app = str(action.args.get("app", ""))
            if not app or "/" in app:
                raise ValueError("app.open requires a plain application name")
            subprocess.run(["open", "-a", app], check=True, timeout=10)
            return f"opened {app}"
        if action.kind == "tree.inspect":
            return str(self.inspect_tree().to_dict())[:2000]
        if action.kind == "window.active":
            w = self.active_window()
            return f"{w.app_name} — {w.title}"
        raise NotImplementedError(f"{action.kind} not implemented in Phase 1")
