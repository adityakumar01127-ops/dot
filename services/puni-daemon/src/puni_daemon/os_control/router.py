"""PermissionRouter — the only path from an ActionSpec to OSAdapter.perform().

Tier 0 runs immediately, Tier 1 runs with an ACTING HUD, Tier 2 must clear the
Tier2Gate first. Interrupts cancel the in-flight action and clear the queue.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from puni_protocol import OsActionResultParams

from ..errors import PermissionMissing
from ..safety.gate import Decision, Tier2Gate
from ..safety.tiers import ActionSpec, Tier, classify
from .base import OSAdapter

log = logging.getLogger(__name__)

SetState = Callable[..., Awaitable[None]]
EmitResult = Callable[[OsActionResultParams], Awaitable[None]]


class PermissionRouter:
    def __init__(self, adapter: OSAdapter, gate: Tier2Gate, set_state: SetState, emit_result: EmitResult) -> None:
        self.adapter = adapter
        self.gate = gate
        self._set_state = set_state
        self._emit = emit_result
        self._queue: asyncio.Queue[ActionSpec] = asyncio.Queue()
        self._current: Optional[asyncio.Task] = None

    # --- queue (OS inputs that barge-in / interrupt must clear) ---------------
    def enqueue(self, action: ActionSpec) -> None:
        self._queue.put_nowait(action)

    @property
    def queued(self) -> int:
        return self._queue.qsize()

    def clear_queue(self) -> int:
        n = 0
        while not self._queue.empty():
            self._queue.get_nowait()
            n += 1
        return n

    async def drain(self) -> list[OsActionResultParams]:
        results = []
        while not self._queue.empty():
            results.append(await self.execute(self._queue.get_nowait()))
        return results

    def abort(self) -> None:
        self.clear_queue()
        self.gate.abort_all()
        if self._current and not self._current.done():
            self._current.cancel()

    # --- execution --------------------------------------------------------------
    async def execute(self, action: ActionSpec, *, keep_acting: bool = False) -> OsActionResultParams:
        self._current = asyncio.ensure_future(self._execute(action, keep_acting=keep_acting))
        try:
            return await self._current
        except asyncio.CancelledError:
            result = OsActionResultParams(action_id=action.action_id, status="aborted",
                                          tier=int(classify(action)), detail="interrupted")
            await self._emit(result)
            return result
        finally:
            self._current = None

    async def _execute(self, action: ActionSpec, *, keep_acting: bool = False) -> OsActionResultParams:
        tier = classify(action)
        if tier is Tier.T2:
            decision = await self.gate.request(action)
            if decision is not Decision.APPROVED:
                result = OsActionResultParams(
                    action_id=action.action_id,
                    status="aborted" if decision is Decision.ABORTED else "denied",
                    tier=2, detail=decision.value,
                )
                await self._set_state("DORMANT")
                await self._emit(result)
                return result

        if tier is not Tier.T0:
            await self._set_state("ACTING", label=(action.target_label or action.kind)[:48])
        try:
            detail = await asyncio.to_thread(self.adapter.perform, action)
            result = OsActionResultParams(action_id=action.action_id, status="ok", tier=int(tier),
                                          detail=str(detail)[:500] if detail else None)
        except PermissionMissing as e:
            log.error("permission missing: %s", e)
            await self._set_state("DORMANT", label=e.hud_label)
            result = OsActionResultParams(action_id=action.action_id, status="error", tier=int(tier),
                                          detail=f"permission:{e.kind} — {e.hint}")
            await self._emit(result)
            return result
        except Exception as e:  # surfaced, never swallowed
            log.exception("action %s failed", action.action_id)
            result = OsActionResultParams(action_id=action.action_id, status="error", tier=int(tier),
                                          detail=f"{type(e).__name__}: {e}"[:500])
        if tier is not Tier.T0 and not keep_acting:
            await self._set_state("DORMANT")
        await self._emit(result)
        return result
