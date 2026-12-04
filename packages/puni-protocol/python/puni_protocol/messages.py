"""Pydantic v2 mirror of packages/puni-protocol/src/index.ts.

Both implementations are validated against the shared ``fixtures/`` directory
so the TypeScript and Python contracts cannot drift.
"""
from __future__ import annotations

from typing import Annotated, Literal, Optional, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

PROTOCOL_VERSION = "0.2.0"
DEFAULT_HUD_URL = "ws://127.0.0.1:8765/ws/hud"

HudState = Literal["DORMANT", "LISTENING", "ACTING", "CONFIRM", "INTERACT"]
HUD_STATES: tuple[str, ...] = ("DORMANT", "LISTENING", "ACTING", "CONFIRM", "INTERACT")
TierLiteral = Literal[0, 1, 2]
InterruptReason = Literal["hotkey", "click", "voice", "gesture", "system"]
InputSource = Literal["typed", "chip"]
ActionStatus = Literal["ok", "denied", "error", "aborted"]
RpcId = Union[str, int]
ChoiceStr = Annotated[str, Field(min_length=1, max_length=48)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class HudSetStateParams(_Strict):
    state: HudState
    label: Optional[Annotated[str, Field(max_length=48)]] = None
    tier2_action_summary: Optional[Annotated[str, Field(min_length=1, max_length=200)]] = None
    request_id: Optional[UUID] = None
    message: Optional[Annotated[str, Field(max_length=500)]] = None
    choices: Optional[Annotated[list[ChoiceStr], Field(max_length=4)]] = None
    attention: Optional[bool] = None
    locked: Optional[bool] = None

    @model_validator(mode="after")
    def _confirm_requires_summary(self) -> "HudSetStateParams":
        if self.state == "CONFIRM" and (not self.tier2_action_summary or self.request_id is None):
            raise ValueError("CONFIRM requires tier2_action_summary and request_id")
        return self


class AgentInterruptParams(_Strict):
    reason: InterruptReason


class AgentConfirmResponseParams(_Strict):
    request_id: UUID
    approved: bool


class AgentUserInputParams(_Strict):
    text: Annotated[str, Field(min_length=1, max_length=500)]
    source: InputSource


class VoiceTranscriptParams(_Strict):
    text: str
    is_final: bool
    confidence: Optional[Annotated[float, Field(ge=0, le=1)]] = None


class OsActionResultParams(_Strict):
    action_id: Annotated[str, Field(min_length=1)]
    status: ActionStatus
    tier: TierLiteral
    detail: Optional[str] = None


class _Envelope(_Strict):
    jsonrpc: Literal["2.0"] = "2.0"
    id: Optional[RpcId] = None

    def to_wire(self) -> dict:
        return self.model_dump(mode="json", exclude_none=True)


class HudSetState(_Envelope):
    method: Literal["hud.set_state"] = "hud.set_state"
    params: HudSetStateParams


class AgentInterrupt(_Envelope):
    method: Literal["agent.interrupt"] = "agent.interrupt"
    params: AgentInterruptParams


class AgentConfirmResponse(_Envelope):
    method: Literal["agent.confirm_response"] = "agent.confirm_response"
    params: AgentConfirmResponseParams


class AgentUserInput(_Envelope):
    method: Literal["agent.user_input"] = "agent.user_input"
    params: AgentUserInputParams


class VoiceTranscript(_Envelope):
    method: Literal["voice.transcript"] = "voice.transcript"
    params: VoiceTranscriptParams


class OsActionResult(_Envelope):
    method: Literal["os.action_result"] = "os.action_result"
    params: OsActionResultParams


PuniMessage = Annotated[
    Union[
        HudSetState,
        AgentInterrupt,
        AgentConfirmResponse,
        AgentUserInput,
        VoiceTranscript,
        OsActionResult,
    ],
    Field(discriminator="method"),
]

_adapter: TypeAdapter = TypeAdapter(PuniMessage)


def parse_message(data: Union[str, bytes, dict]) -> PuniMessage:
    """Validate an inbound frame. Raises pydantic.ValidationError on bad input."""
    import json

    if isinstance(data, (str, bytes)):
        return _adapter.validate_json(data)
    return _adapter.validate_json(json.dumps(data))


def hud_set_state(
    state: str,
    label: Optional[str] = None,
    tier2_action_summary: Optional[str] = None,
    request_id: Optional[UUID] = None,
    message: Optional[str] = None,
    choices: Optional[list[str]] = None,
    attention: Optional[bool] = None,
    locked: Optional[bool] = None,
) -> HudSetState:
    params = HudSetStateParams(
        state=state,
        label=label,
        tier2_action_summary=tier2_action_summary,
        request_id=request_id,
        message=message,
        choices=choices,
        attention=attention,
        locked=locked,
    )
    return HudSetState(params=params)
