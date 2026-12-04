"""Tier 2 human gate.

A Tier 2 action can only proceed when ``resolve(request_id, True)`` is called
with the exact request_id that was pushed to the HUD. Timeout, denial,
mismatched ids and interrupts all fail closed.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Optional

from .tiers import ActionSpec

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 15.0


class Decision(str, Enum):
    APPROVED = "approved"
    DENIED = "denied"
    TIMEOUT = "timeout"
    ABORTED = "aborted"


ShowConfirm = Callable[[uuid.UUID, str], Awaitable[None]]


@dataclass
class _Pending:
    action: ActionSpec
    future: "asyncio.Future[Decision]"


class Tier2Gate:
    def __init__(self, show_confirm: ShowConfirm, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self._show_confirm = show_confirm
        self.timeout_s = timeout_s
        self._pending: dict[uuid.UUID, _Pending] = {}

    @property
    def pending_ids(self) -> list[uuid.UUID]:
        return list(self._pending)

    async def request(self, action: ActionSpec) -> Decision:
        request_id = uuid.uuid4()
        fut: asyncio.Future[Decision] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = _Pending(action, fut)
        try:
            await self._show_confirm(request_id, action.summary())
            return await asyncio.wait_for(asyncio.shield(fut), timeout=self.timeout_s)
        except asyncio.TimeoutError:
            log.info("tier2 %s timed out", request_id)
            return Decision.TIMEOUT
        except asyncio.CancelledError:
            return Decision.ABORTED
        finally:
            self._pending.pop(request_id, None)
            if not fut.done():
                fut.cancel()

    def resolve(self, request_id: uuid.UUID, approved: bool) -> bool:
        """Returns True if a pending request matched. Unknown ids are ignored."""
        pending = self._pending.get(request_id)
        if pending is None or pending.future.done():
            log.warning("confirm_response for unknown request %s ignored", request_id)
            return False
        pending.future.set_result(Decision.APPROVED if approved is True else Decision.DENIED)
        return True

    def abort_all(self) -> int:
        n = 0
        for p in list(self._pending.values()):
            if not p.future.done():
                p.future.set_result(Decision.ABORTED)
                n += 1
        return n
