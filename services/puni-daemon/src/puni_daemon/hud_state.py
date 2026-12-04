"""Authoritative HUD state machine. The daemon owns HUD state; the dot renders it."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from uuid import UUID

from .errors import InvalidTransition

DORMANT, LISTENING, ACTING, CONFIRM, INTERACT = "DORMANT", "LISTENING", "ACTING", "CONFIRM", "INTERACT"

ALL_STATES = frozenset({DORMANT, LISTENING, ACTING, CONFIRM, INTERACT})

ALLOWED: dict[str, frozenset[str]] = {
    DORMANT: ALL_STATES,
    LISTENING: ALL_STATES,
    ACTING: ALL_STATES,
    CONFIRM: ALL_STATES,
    INTERACT: ALL_STATES,
}


@dataclass
class HudSnapshot:
    state: str = DORMANT
    label: Optional[str] = None
    tier2_action_summary: Optional[str] = None
    request_id: Optional[UUID] = None
    message: Optional[str] = None
    choices: Optional[list[str]] = None
    attention: Optional[bool] = None
    locked: Optional[bool] = None


@dataclass
class HudStateMachine:
    snapshot: HudSnapshot = field(default_factory=HudSnapshot)

    @property
    def state(self) -> str:
        return self.snapshot.state

    def can_transition(self, new: str) -> bool:
        return new == self.state or new in ALLOWED.get(self.state, frozenset())

    def transition(
        self,
        new: str,
        *,
        label: Optional[str] = None,
        tier2_action_summary: Optional[str] = None,
        request_id: Optional[UUID] = None,
        message: Optional[str] = None,
        choices: Optional[list[str]] = None,
        attention: Optional[bool] = None,
        locked: Optional[bool] = None,
    ) -> HudSnapshot:
        if new not in ALLOWED:
            raise InvalidTransition(f"unknown state {new!r}")
        if not self.can_transition(new):
            raise InvalidTransition(f"{self.state} -> {new} not allowed")
        if new == CONFIRM and (not tier2_action_summary or request_id is None):
            raise InvalidTransition("CONFIRM requires tier2_action_summary and request_id")
        self.snapshot = HudSnapshot(
            state=new,
            label=label,
            tier2_action_summary=tier2_action_summary if new == CONFIRM else None,
            request_id=request_id if new == CONFIRM else None,
            message=message if new == INTERACT else None,
            choices=choices[:4] if (new == INTERACT and choices) else None,
            attention=attention,
            locked=locked,
        )
        return self.snapshot

    def force_dormant(self) -> HudSnapshot:
        """Kill-switch path: always legal from any state."""
        self.snapshot = HudSnapshot(DORMANT)
        return self.snapshot
