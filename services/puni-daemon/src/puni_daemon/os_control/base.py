from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from ..safety.tiers import ActionSpec


@dataclass
class WindowInfo:
    app_name: Optional[str]
    pid: Optional[int]
    title: Optional[str]


@dataclass
class UINode:
    role: str
    title: Optional[str] = None
    children: list["UINode"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "title": self.title, "children": [c.to_dict() for c in self.children]}


class OSAdapter(Protocol):
    name: str

    def permissions(self) -> dict[str, bool]:
        """Map of permission kind -> granted. Unknown permissions are omitted."""

    def active_window(self) -> WindowInfo: ...

    def inspect_tree(self, max_depth: int = 3) -> UINode: ...

    def perform(self, action: ActionSpec) -> str:
        """Execute an already-authorised action. Only PermissionRouter may call this."""
