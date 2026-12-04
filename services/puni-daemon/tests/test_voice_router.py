"""Unit tests for VoiceIntentRouter (open app, voice confirm/cancel, stop, echo)."""
import asyncio

from puni_daemon.os_control.null import NullAdapter
from puni_daemon.runtime import PuniRuntime
from puni_daemon.voice_router import VoiceIntentRouter


async def test_open_app_dispatches_tier1_action():
    adapter = NullAdapter()
    rt = PuniRuntime(adapter=adapter)
    vr = VoiceIntentRouter(rt, echo_hold_s=0.05)
    await vr.on_transcript("Hepuni. Open a Calculator.", True, 0.95)
    await asyncio.sleep(0.05)
    assert len(adapter.performed) == 1
    assert adapter.performed[0].kind == "app.open"
    assert adapter.performed[0].args == {"app": "Calculator"}
    assert rt.hud.state == "DORMANT"


async def test_delete_test_file_opens_tier2_gate_and_voice_confirm_approves():
    adapter = NullAdapter()
    rt = PuniRuntime(adapter=adapter, gate_timeout_s=5.0)
    vr = VoiceIntentRouter(rt, echo_hold_s=0.05)

    await vr.on_transcript("Delete test file", True, 0.92)
    await asyncio.sleep(0.05)
    assert rt.hud.state == "CONFIRM"
    assert adapter.performed == []

    await vr.on_transcript("Confirm!", True, 0.99)
    await asyncio.sleep(0.05)
    assert len(adapter.performed) == 1
    assert adapter.performed[0].kind == "file.delete"
    assert adapter.performed[0].args["dry_run"] is True
    assert rt.hud.state == "DORMANT"


async def test_voice_cancel_denies_tier2_gate():
    adapter = NullAdapter()
    rt = PuniRuntime(adapter=adapter, gate_timeout_s=5.0)
    vr = VoiceIntentRouter(rt, echo_hold_s=0.05)

    await vr.on_transcript("delete demo file", True, 0.9)
    await asyncio.sleep(0.05)
    assert rt.hud.state == "CONFIRM"

    await vr.on_transcript("Cancel", True, 0.98)
    await asyncio.sleep(0.05)
    assert adapter.performed == []
    assert rt.hud.state == "DORMANT"


async def test_stop_triggers_interrupt():
    rt = PuniRuntime(adapter=NullAdapter())
    await rt.set_state("ACTING", label="Working")
    vr = VoiceIntentRouter(rt)
    await vr.on_transcript("Stop.", True, 0.99)
    assert rt.interrupts == 1
    assert rt.hud.state == "DORMANT"


async def test_freeform_speech_shows_echo_pill_then_returns_dormant():
    rt = PuniRuntime(adapter=NullAdapter())
    vr = VoiceIntentRouter(rt, echo_hold_s=0.08)
    await vr.on_transcript("Hello Puni!", True, 0.91)
    await asyncio.sleep(0.02)
    assert rt.hud.state == "ACTING"
    assert "Hello Puni" in (rt.hud.snapshot.label or "")
    await asyncio.sleep(0.1)
    assert rt.hud.state == "DORMANT"
