from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from ..safety.tiers import ActionSpec


@dataclass
class WindowInfo:
    app_name: Optional[str]
    pid: Optional[int]
    title: Optional[str]
    domain: Optional[str] = None


@dataclass
class UINode:
    role: str
    title: Optional[str] = None
    children: list["UINode"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "title": self.title, "children": [c.to_dict() for c in self.children]}


@dataclass
class UIElement:
    """Flattened interactive Accessibility element with logical screen center (x, y)."""

    id: int
    role: str
    label: str
    x: int
    y: int
    width: int
    height: int
    value: Optional[str] = None
    source: str = "ax"  # "ax" | "dom" | "som_visual"
    dom_id: Optional[int] = None
    is_password: bool = False

    def format_compact(self) -> str:
        val = f" val={self.value[:30]!r}" if self.value else ""
        src = f" [{self.source}]" if self.source != "ax" else ""
        return f"[{self.id}]{src} {self.role} {self.label!r}{val} @({self.x},{self.y} {self.width}x{self.height})"


@dataclass
class ScreenState:
    window: WindowInfo
    screen_width: int
    screen_height: int
    elements: list[UIElement] = field(default_factory=list)
    screenshot_jpeg_b64: Optional[str] = None
    raw_screenshot_jpeg_b64: Optional[str] = None
    screenshot_error: Optional[str] = None

    def element_by_id(self, el_id: int) -> Optional[UIElement]:
        for e in self.elements:
            if e.id == el_id:
                return e
        return None

    def nearest_element(self, x: int, y: int, radius_px: int = 48) -> Optional[UIElement]:
        best: Optional[UIElement] = None
        best_d2 = radius_px * radius_px
        for e in self.elements:
            # Prefer elements whose bounding box contains (x, y), else within radius
            in_box = (
                abs(x - e.x) <= max(e.width // 2, 12)
                and abs(y - e.y) <= max(e.height // 2, 12)
            )
            d2 = (x - e.x) ** 2 + (y - e.y) ** 2
            if in_box or d2 <= best_d2:
                if best is None or d2 < best_d2:
                    best = e
                    best_d2 = d2
        return best


class OSAdapter(Protocol):
    name: str

    def permissions(self) -> dict[str, bool]:
        """Map of permission kind -> granted. Unknown permissions are omitted."""

    def active_window(self) -> WindowInfo: ...

    def inspect_tree(self, max_depth: int = 3) -> UINode: ...

    def observe_screen(self, include_screenshot: bool = True) -> ScreenState: ...

    def perform(self, action: ActionSpec) -> str:
        """Execute an already-authorised action. Only PermissionRouter may call this."""
