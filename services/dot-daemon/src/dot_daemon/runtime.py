"""DotRuntime wires the state machine, hub, Tier 2 gate, router and barge-in together."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional
import uuid

from fastapi import WebSocket
from pydantic import ValidationError

from dot_protocol import (
    AgentConfirmResponse,
    AgentInterrupt,
    AgentUserInput,
    HudSetState,
    HudSetStateParams,
    OsActionResult,
    OsActionResultParams,
    VoiceTranscript,
    VoiceTranscriptParams,
    parse_message,
)

from .audio.barge_in import BargeInController
from .audio.base import TTS
from .audio.earcons import play_earcon
from .errors import InvalidTransition
from .hud_state import HudStateMachine
from .os_control.base import OSAdapter
from .os_control.null import NullAdapter
from .os_control.router import PermissionRouter
from .safety.gate import DEFAULT_TIMEOUT_S, Tier2Gate

log = logging.getLogger(__name__)

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
KNOWN_METHODS = {
    "hud.set_state",
    "agent.interrupt",
    "agent.confirm_response",
    "agent.user_input",
    "voice.transcript",
    "os.action_result",
}


def rpc_error(code: int, message: str, id_: Any = None, data: Any = None) -> dict:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": id_, "error": err}


class DotRuntime:
    def __init__(self, adapter: Optional[OSAdapter] = None, tts: Optional[TTS] = None,
                 gate_timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self.hud = HudStateMachine()
        self.clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self.gate = Tier2Gate(self._show_confirm, timeout_s=gate_timeout_s)
        self.router = PermissionRouter(adapter or NullAdapter(), self.gate, self.set_state, self._emit_result)
        self.tts = tts
        self.barge_in = BargeInController(tts, self.set_state, self.router.clear_queue, lambda: self.hud.state)
        self.on_client_state_change: Optional[Callable[[str], None]] = None
        self.on_user_input: Optional[Callable[[str, str], Awaitable[None]]] = None
        self.on_interrupt: Optional[Callable[[str], Any]] = None
        self.interrupts = 0

    # --- outbound --------------------------------------------------------------
    def snapshot_message(self) -> dict:
        s = self.hud.snapshot
        params = HudSetStateParams(
            state=s.state,
            label=s.label,
            tier2_action_summary=s.tier2_action_summary,
            request_id=s.request_id,
            message=s.message,
            choices=s.choices,
            attention=s.attention,
            locked=s.locked,
        )
        return HudSetState(params=params).to_wire()

    async def broadcast(self, message: dict) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def set_state(
        self,
        state: str,
        *,
        label: Optional[str] = None,
        tier2_action_summary: Optional[str] = None,
        request_id: Optional[uuid.UUID] = None,
        message: Optional[str] = None,
        choices: Optional[list[str]] = None,
        attention: Optional[bool] = None,
        locked: Optional[bool] = None,
    ) -> None:
        self.hud.transition(
            state,
            label=label,
            tier2_action_summary=tier2_action_summary,
            request_id=request_id,
            message=message,
            choices=choices,
            attention=attention,
            locked=locked,
        )
        await self.broadcast(self.snapshot_message())

    async def _show_confirm(self, request_id: uuid.UUID, summary: str) -> None:
        vault = getattr(self, "_vault", None)
        earcons_on = True
        if vault is not None:
            try:
                earcons_on = bool(vault.load().earcons_enabled)
            except Exception:
                pass
        play_earcon("confirm", enabled=earcons_on)
        await self.set_state("CONFIRM", tier2_action_summary=summary, request_id=request_id)

    async def _emit_result(self, result: OsActionResultParams) -> None:
        await self.broadcast(OsActionResult(params=result).to_wire())

    async def emit_transcript(self, text: str, is_final: bool, confidence: Optional[float]) -> None:
        await self.broadcast(VoiceTranscript(params=VoiceTranscriptParams(
            text=text, is_final=is_final, confidence=confidence)).to_wire())

    # --- interrupt / kill-switch ----------------------------------------------
    async def interrupt(self, reason: str) -> None:
        self.interrupts += 1
        log.warning("agent.interrupt reason=%s", reason)
        if self.tts is not None and self.tts.is_playing:
            self.tts.cancel()
        for t in self.barge_in.active_llm_tasks:
            t.cancel()
        if self.on_interrupt is not None:
            try:
                self.on_interrupt(reason)
            except Exception:
                pass
        self.router.abort()
        self.hud.force_dormant()
        await self.broadcast(self.snapshot_message())

    # --- inbound ---------------------------------------------------------------
    async def handle_frame(self, raw: str) -> Optional[dict]:
        """Process one inbound text frame. Returns a direct reply (result/error) or None."""
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return rpc_error(PARSE_ERROR, "Parse error")
        id_ = obj.get("id") if isinstance(obj, dict) else None
        if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or not isinstance(obj.get("method"), str):
            return rpc_error(INVALID_REQUEST, "Invalid Request", id_)
        if obj["method"] not in KNOWN_METHODS:
            return rpc_error(METHOD_NOT_FOUND, f"Method not found: {obj['method']}", id_)
        try:
            msg = parse_message(raw)
        except ValidationError as e:
            return rpc_error(INVALID_PARAMS, "Invalid params", id_, e.errors(include_url=False, include_context=False))

        result: Any = {"ok": True}
        if isinstance(msg, AgentInterrupt):
            await self.interrupt(msg.params.reason)
        elif isinstance(msg, AgentConfirmResponse):
            matched = self.gate.resolve(msg.params.request_id, msg.params.approved)
            result = {"matched": matched}
        elif isinstance(msg, AgentUserInput):
            if self.on_user_input is not None:
                await self.on_user_input(msg.params.text, msg.params.source)
        elif isinstance(msg, HudSetState):
            if msg.params.state == "CONFIRM":
                return rpc_error(INVALID_PARAMS, "CONFIRM is daemon-owned", id_)
            try:
                await self.set_state(
                    msg.params.state,
                    label=msg.params.label,
                    message=msg.params.message,
                    choices=msg.params.choices,
                )
                if self.on_client_state_change is not None:
                    self.on_client_state_change(msg.params.state)
            except InvalidTransition as e:
                return rpc_error(INVALID_PARAMS, str(e), id_)
        elif isinstance(msg, VoiceTranscript):
            await self.broadcast(msg.to_wire())
        else:  # os.action_result is daemon -> client only
            return rpc_error(INVALID_REQUEST, f"{msg.method} is outbound-only", id_)
        return {"jsonrpc": "2.0", "id": id_, "result": result} if id_ is not None else None
