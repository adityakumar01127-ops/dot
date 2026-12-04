"""Unit tests for the Multimodal AgentLoop, hybrid grounding, and anti-spoofing Tier 2 checks."""
import asyncio

from puni_daemon.os_control.base import ScreenState, UIElement
from puni_daemon.os_control.null import NullAdapter
from puni_daemon.planner.agent import AgentLoop, resolve_planned_action
from puni_daemon.planner.schema import PlannedAction, StepPlan, inline_json_schema
from puni_daemon.runtime import PuniRuntime
from puni_daemon.safety.tiers import ActionSpec, Tier, classify


class ScriptedPlanner:
    name = "scripted"

    def __init__(self, plans: list[StepPlan]) -> None:
        self._plans = list(plans)
        self.calls: list[tuple[str, list[str]]] = []

    async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str]) -> StepPlan:
        self.calls.append((goal, list(history)))
        return self._plans.pop(0)


def test_inline_json_schema_has_no_refs():
    schema = inline_json_schema(StepPlan)
    dumped = str(schema)
    assert "$ref" not in dumped and "$defs" not in dumped


def test_cmd_backspace_shortcut_is_tier2():
    spec = ActionSpec(kind="key.press", args={"key": "backspace", "modifiers": ["cmd"]})
    assert classify(spec) is Tier.T2


def test_visual_coordinates_snap_os_role_and_label_preventing_tier2_bypass():
    # Button at (1152, 90) on 1440x900 corresponds to x_norm=800, y_norm=100
    els = [UIElement(id=1, role="AXButton", label="Delete Photo", x=1152, y=90, width=80, height=32)]
    screen = NullAdapter(elements=els).observe_screen()
    # Even if LLM omits target_label and require_confirmation, OS element truth forces Tier 2!
    planned = PlannedAction(kind="click", x_norm=800, y_norm=100)
    spec = resolve_planned_action(planned, screen, "Clicking button")
    assert classify(spec) is Tier.T2
    assert "Delete Photo" in (spec.target_label or "")


async def test_multistep_youtube_search_stays_acting_until_done():
    els = [UIElement(id=3, role="AXSearchField", label="Search", x=640, y=110, width=400, height=36)]
    adapter = NullAdapter(elements=els)
    rt = PuniRuntime(adapter=adapter)

    visited_states: list[str] = []
    orig_set = rt.set_state

    async def spy_set(state: str, **kw):
        visited_states.append(state)
        await orig_set(state, **kw)

    rt.set_state = spy_set  # type: ignore[method-assign]

    planner = ScriptedPlanner([
        StepPlan(
            thought="YouTube is not open yet; open the desktop app first.",
            status="continue",
            hud_verb="Opening YouTube",
            action=PlannedAction(kind="app.open", app="YouTube"),
        ),
        StepPlan(
            thought="YouTube is open; type Godzilla into Search [3] and submit.",
            status="continue",
            hud_verb="Searching Godzilla",
            action=PlannedAction(
                kind="type.text",
                element_id=3,
                text="Godzilla",
                submit_after_typing=True,
            ),
        ),
        StepPlan(
            thought="Search results for Godzilla are visible on screen.",
            status="done",
            hud_verb="Done",
            spoken_summary="Searched Godzilla on YouTube.",
        ),
    ])

    loop = AgentLoop(rt, planner, step_settle_s=0.01)
    outcome = await loop.run_goal("Open YouTube and search Godzilla")

    assert outcome == "done"
    assert [a.kind for a in adapter.performed] == ["app.open", "type.text"]
    assert adapter.performed[0].args == {"app": "YouTube"}
    assert adapter.performed[1].text == "Godzilla"
    assert adapter.performed[1].args == {"x": 640, "y": 110, "clear": False, "submit": True}
    # Never collapsed to DORMANT mid-goal!
    assert "DORMANT" not in visited_states


async def test_tier2_step_pauses_agent_loop_until_confirmed():
    els = [UIElement(id=7, role="AXButton", label="Send", x=900, y=500, width=72, height=30)]
    adapter = NullAdapter(elements=els)
    rt = PuniRuntime(adapter=adapter, gate_timeout_s=5.0)
    planner = ScriptedPlanner([
        StepPlan(
            thought="Click Send button to share photo.",
            status="continue",
            hud_verb="Sending photo",
            action=PlannedAction(kind="click", element_id=7, target_label="Send"),
        ),
        StepPlan(thought="Sent.", status="done", hud_verb="Sent"),
    ])
    loop = AgentLoop(rt, planner, step_settle_s=0.01)
    task = asyncio.create_task(loop.run_goal("Send the selected photo"))
    await asyncio.sleep(0.05)

    assert rt.hud.state == "CONFIRM"
    assert adapter.performed == []

    rt.gate.resolve(rt.gate.pending_ids[0], True)
    outcome = await task
    assert outcome == "done"
    assert len(adapter.performed) == 1
