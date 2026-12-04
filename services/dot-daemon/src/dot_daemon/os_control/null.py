from __future__ import annotations

from typing import Optional

from ..safety.tiers import ActionSpec
from .base import ScreenState, UIElement, UINode, WindowInfo


class NullAdapter:
    """Records actions instead of executing them. Used in tests and on unsupported OSes."""

    name = "null"

    def __init__(self, elements: Optional[list[UIElement]] = None) -> None:
        self.performed: list[ActionSpec] = []
        self._elements = elements or []

    def permissions(self) -> dict[str, bool]:
        return {}

    def active_window(self) -> WindowInfo:
        return WindowInfo(app_name="TestApp", pid=100, title="Main Window")

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        return UINode(role="root")

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
        return ScreenState(
            window=self.active_window(),
            screen_width=1440,
            screen_height=900,
            elements=list(self._elements),
            screenshot_jpeg_b64=None,
        )

    def perform(self, action: ActionSpec) -> str:
        self.performed.append(action)
        return f"recorded {action.kind}"
