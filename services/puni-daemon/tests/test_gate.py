"""Tier 2 safety gate: destructive actions must never auto-execute."""
import asyncio
import uuid

import pytest

from puni_daemon.os_control.null import NullAdapter
from puni_daemon.os_control.router import PermissionRouter
from puni_daemon.safety.gate import Decision, Tier2Gate
from puni_daemon.safety.tiers import ActionSpec


class Harness:
    def __init__(self, timeout_s: float = 0.3) -> None:
        self.adapter = NullAdapter()
        self.states: list[tuple[str, dict]] = []
        self.results = []
        self.confirm_ids: list[uuid.UUID] = []
        self.confirm_shown = asyncio.Event()
        self.gate = Tier2Gate(self._show, timeout_s=timeout_s)
        self.router = PermissionRouter(self.adapter, self.gate, self._set_state, self._emit)

    async def _show(self, request_id, summary):
        self.confirm_ids.append(request_id)
        self.states.append(("CONFIRM", {"summary": summary}))
        self.confirm_shown.set()

    async def _set_state(self, state, **kw):
        self.states.append((state, kw))

    async def _emit(self, r):
        self.results.append(r)


DELETE = ActionSpec(kind="file.delete", args={"path": "/tmp/x"})


async def test_tier2_times_out_without_approval():
    h = Harness(timeout_s=0.2)
    r = await h.router.execute(DELETE)
    assert r.status == "denied" and r.detail == "timeout" and r.tier == 2
    assert h.adapter.performed == []
    assert h.states[0][0] == "CONFIRM"
    assert h.gate.pending_ids == []


async def test_tier2_denied():
    h = Harness(timeout_s=5)
    task = asyncio.create_task(h.router.execute(DELETE))
    await h.confirm_shown.wait()
    assert h.gate.resolve(h.confirm_ids[0], False)
    r = await task
    assert r.status == "denied" and h.adapter.performed == []


async def test_tier2_mismatched_request_id_is_ignored():
    h = Harness(timeout_s=0.3)
    task = asyncio.create_task(h.router.execute(DELETE))
    await h.confirm_shown.wait()
    assert h.gate.resolve(uuid.uuid4(), True) is False
    r = await task
    assert r.status == "denied" and h.adapter.performed == []


async def test_tier2_interrupt_aborts():
    h = Harness(timeout_s=5)
    task = asyncio.create_task(h.router.execute(DELETE))
    await h.confirm_shown.wait()
    h.router.abort()
    r = await task
    assert r.status == "aborted" and h.adapter.performed == []


async def test_tier2_approved_executes_exactly_once():
    h = Harness(timeout_s=5)
    task = asyncio.create_task(h.router.execute(DELETE))
    await h.confirm_shown.wait()
    rid = h.confirm_ids[0]
    assert h.gate.resolve(rid, True)
    assert h.gate.resolve(rid, True) is False  # replay rejected
    r = await task
    assert r.status == "ok" and h.adapter.performed == [DELETE]
    assert [s for s, _ in h.states] == ["CONFIRM", "ACTING", "DORMANT"]


async def test_truthy_non_bool_never_approves():
    h = Harness(timeout_s=5)
    task = asyncio.create_task(h.gate.request(DELETE))
    await h.confirm_shown.wait()
    h.gate.resolve(h.confirm_ids[0], 1)  # type: ignore[arg-type]
    assert await task is Decision.DENIED


async def test_tier0_and_tier1_never_hit_gate():
    h = Harness()
    await h.router.execute(ActionSpec(kind="scroll"))
    await h.router.execute(ActionSpec(kind="app.open", args={"app": "Safari"}))
    assert h.confirm_ids == [] and len(h.adapter.performed) == 2
    assert [s for s, _ in h.states] == ["ACTING", "DORMANT"]  # only the T1 action shows ACTING


async def test_abort_clears_queue():
    h = Harness()
    for _ in range(3):
        h.router.enqueue(ActionSpec(kind="scroll"))
    h.router.abort()
    assert h.router.queued == 0


async def test_adapter_errors_are_surfaced():
    class Boom(NullAdapter):
        def perform(self, action):
            raise RuntimeError("kaput")

    h = Harness()
    h.router.adapter = Boom()
    r = await h.router.execute(ActionSpec(kind="scroll"))
    assert r.status == "error" and "kaput" in r.detail


async def test_permission_missing_is_surfaced_with_hint():
    from puni_daemon.errors import PermissionMissing

    class NoAX(NullAdapter):
        def perform(self, action):
            raise PermissionMissing("accessibility")

    h = Harness()
    h.router.adapter = NoAX()
    r = await h.router.execute(ActionSpec(kind="app.open", args={"app": "Notes"}))
    assert r.status == "error" and "permission:accessibility" in r.detail
    assert h.states[-1] == ("DORMANT", {"label": "Grant accessibility"})
