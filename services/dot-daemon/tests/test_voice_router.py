"""Unit tests for Hybrid Wake + 10s Follow-up VoiceIntentRouter."""
import asyncio

from dot_daemon.os_control.null import NullAdapter
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.voice_router import VoiceIntentRouter, extract_wake_command


class FakePlanner:
    name = "fake"

    def __init__(self) -> None:
        self.goals: list[str] = []

    async def plan_step(self, goal, screen, history, conversation_context) -> StepPlan:
        if not history:
            self.goals.append(goal)
            return StepPlan(
                thought="Execute single step",
                status="continue",
                hud_verb=f"Doing {goal[:20]}",
                action=PlannedAction(kind="app.open", app="Photos"),
            )
        return StepPlan(thought="Completed", status="done", hud_verb="Done")


def test_extract_wake_variants():
    assert extract_wake_command("Hey Dot, open YouTube and search Godzilla") == (
        True, "open YouTube and search Godzilla"
    )
    assert extract_wake_command("Suno Dot, Open Photos") == (True, "Open Photos")
    # Bare "dot" inside normal English words/phrases must NEVER falsely wake
    assert extract_wake_command("I bought a polka dot shirt") == (False, "I bought a polka dot shirt")
    assert extract_wake_command("Random room chatter") == (False, "Random room chatter")


async def test_ambient_speech_ignored_when_dormant():
    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    planner = FakePlanner()
    vr = VoiceIntentRouter(rt, planner=planner, followup_window_s=0.2, require_wake_when_dormant=True)

    await vr.on_transcript("Now this one bro, I think I am going for it.", True, 0.9)
    await asyncio.sleep(0.05)
    assert planner.goals == []
    assert adapter.performed == []
    assert rt.hud.state == "DORMANT"


async def test_wake_phrase_runs_agent_and_opens_followup_for_chained_command():
    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    planner = FakePlanner()
    vr = VoiceIntentRouter(rt, planner=planner, followup_window_s=0.35, require_wake_when_dormant=True)
    vr.agent.step_settle_s = 0.01
    vr.agent.done_hold_s = 0.01

    # Turn 1 requires wake phrase
    await vr.on_transcript("Hey Dot, open Photos", True, 0.96)
    await asyncio.sleep(0.08)
    assert planner.goals == ["open Photos"]
    assert rt.hud.state == "LISTENING"  # 10s follow-up window active!

    # Turn 2 chained without wake phrase succeeds inside follow-up window
    await vr.on_transcript("Select the first photo", True, 0.94)
    await asyncio.sleep(0.08)
    assert planner.goals == ["open Photos", "Select the first photo"]

    # After follow-up expires, returns cleanly to DORMANT
    await asyncio.sleep(0.45)
    assert rt.hud.state == "DORMANT"


async def test_dot_click_opens_listening_without_wake_word():
    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    planner = FakePlanner()
    vr = VoiceIntentRouter(rt, planner=planner, followup_window_s=0.3, require_wake_when_dormant=True)
    vr.agent.step_settle_s = 0.01
    vr.agent.done_hold_s = 0.01

    await rt.handle_frame('{"jsonrpc":"2.0","method":"hud.set_state","params":{"state":"LISTENING"}}')
    await vr.on_transcript("Open YouTube and search Godzilla", True, 0.95)
    await asyncio.sleep(0.08)
    assert planner.goals == ["Open YouTube and search Godzilla"]


async def test_delete_test_file_and_voice_confirm():
    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter, gate_timeout_s=5.0)
    vr = VoiceIntentRouter(rt, planner=FakePlanner(), followup_window_s=0.2)

    await vr.on_transcript("Hey Dot, delete test file", True, 0.95)
    await asyncio.sleep(0.05)
    assert rt.hud.state == "CONFIRM"
    assert adapter.performed == []

    await vr.on_transcript("Confirm!", True, 0.99)
    await asyncio.sleep(0.05)
    assert len(adapter.performed) == 1
    assert adapter.performed[0].kind == "file.delete"


async def test_stop_triggers_interrupt_and_closes_followup():
    rt = DotRuntime(adapter=NullAdapter())
    vr = VoiceIntentRouter(rt, planner=FakePlanner(), followup_window_s=5.0)
    vr.open_followup_window(5.0)
    await rt.set_state("ACTING", label="Working")
    await vr.on_transcript("Stop.", True, 0.99)
    assert rt.interrupts == 1
    assert rt.hud.state == "DORMANT"
    assert not vr.in_followup_window
