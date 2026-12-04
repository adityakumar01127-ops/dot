"""Windows adapter (Phase 1 stub): foreground window via ctypes, UIA tree TBD."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from ..safety.tiers import ActionSpec
from .base import ScreenState, UINode, WindowInfo


class WindowsAdapter:  # pragma: no cover - exercised only on Windows
    name = "windows"

    def permissions(self) -> dict[str, bool]:
        return {"accessibility": True}

    def active_window(self) -> WindowInfo:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return WindowInfo(app_name=None, pid=int(pid.value), title=buf.value or None)

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        return UINode(role="Window", title=self.active_window().title)

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        return ScreenState(window=self.active_window(), screen_width=1920, screen_height=1080)

    def perform(self, action: ActionSpec) -> str:
        if action.kind == "window.active":
            return str(self.active_window().title)
        raise NotImplementedError(f"{action.kind} not implemented in Phase 1")
