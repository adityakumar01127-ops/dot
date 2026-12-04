"""Errors that must be surfaced to the user (never swallowed, per AGENTS.md)."""
from __future__ import annotations

from typing import Literal

PermissionKind = Literal["accessibility", "screen_recording", "microphone", "camera"]

ONBOARDING_HINTS: dict[str, str] = {
    "accessibility": "Grant Accessibility: System Settings > Privacy & Security > Accessibility",
    "screen_recording": "Grant Screen Recording: System Settings > Privacy & Security > Screen Recording",
    "microphone": "Grant Microphone: System Settings > Privacy & Security > Microphone",
    "camera": "Grant Camera: System Settings > Privacy & Security > Camera",
}


class PermissionMissing(RuntimeError):
    def __init__(self, kind: PermissionKind, detail: str = "") -> None:
        self.kind = kind
        self.hint = ONBOARDING_HINTS[kind]
        super().__init__(f"{kind} permission missing. {self.hint}" + (f" ({detail})" if detail else ""))

    @property
    def hud_label(self) -> str:
        return f"Grant {self.kind.replace('_', ' ')}"[:48]


class InvalidTransition(ValueError):
    pass
