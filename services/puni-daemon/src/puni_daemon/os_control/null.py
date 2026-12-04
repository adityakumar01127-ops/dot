from __future__ import annotations

from ..safety.tiers import ActionSpec
from .base import UINode, WindowInfo


class NullAdapter:
    """Records actions instead of executing them. Used in tests and on unsupported OSes."""

    name = "null"

    def __init__(self) -> None:
        self.performed: list[ActionSpec] = []

    def permissions(self) -> dict[str, bool]:
        return {}

    def active_window(self) -> WindowInfo:
        return WindowInfo(app_name=None, pid=None, title=None)

    def inspect_tree(self, max_depth: int = 3) -> UINode:
        return UINode(role="root")

    def perform(self, action: ActionSpec) -> str:
        self.performed.append(action)
        return f"recorded {action.kind}"
