"""Unit & integration tests for reliable ticket booking and complex multi-step web workflows."""
from __future__ import annotations

import asyncio

from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.macos import match_dropdown_element, merge_prioritized_elements
from dot_daemon.planner.agent import (
    MAX_COMPOUND_STEPS,
    AgentLoop,
    estimate_step_budget,
    merge_workflow_goal,
    resolve_planned_action,
)
from dot_daemon.planner.free_providers import parse_step_plan_payload
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify


def test_booking_and_route_phrases_receive_24_step_budget() -> None:
    assert MAX_COMPOUND_STEPS == 24
    assert estimate_step_budget("i want to travel from delhi to Bihar complete the booking process") == 24
    assert estimate_step_budget("Book a train ticket for me") == 24
    assert estimate_step_budget("Search flights from Mumbai to Bengaluru tomorrow") == 24
    assert estimate_step_budget("Open ConfirmTkt and check seats") == 24
    # Simple single-step OS commands stay tight at 8
    assert estimate_step_budget("Open Safari") == 8


def test_merge_workflow_goal_preserves_booking_across_answers_and_resumes() -> None:
    pending = "Book a train ticket for me"
    merged = merge_workflow_goal(pending, "New Delhi to Patna tomorrow 3A")
    assert "Book a train ticket for me" in merged
    assert "New Delhi to Patna tomorrow 3A" in merged
    assert estimate_step_budget(merged) == 24

    # Resume cues after Login / CAPTCHA handoff preserve the full workflow goal
    resumed = merge_workflow_goal(merged, "Continue Booking")
    assert resumed == merged

    logged_in = merge_workflow_goal(merged, "I logged in, go ahead")
    assert "Book a train ticket for me" in logged_in
    assert "logged in" in logged_in

    # Brand-new standalone command starts fresh instead of merging
    fresh = merge_workflow_goal(merged, "Open Spotify and play lofi")
    assert fresh == "Open Spotify and play lofi"


def test_agent_loop_multi_turn_booking_continuity_and_cancel() -> None:
    seen_goals: list[str] = []

    class FakeBookingPlanner:
        name = "fake"

        async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str], **_kw) -> StepPlan:
            seen_goals.append(goal)
            if len(seen_goals) == 1:
                return StepPlan(
                    thought="Need origin and destination",
                    status="ask_admin",
                    hud_verb="Needs travel route",
                    spoken_summary="Where and when would you like to travel?",
                    choices=["Tomorrow", "Today"],
                    needs_attention=True,
                )
            return StepPlan(
                thought="Completed search",
                status="done",
                hud_verb="Trains listed",
                spoken_summary="Here are the trains from New Delhi to Patna.",
            )

    rt = DotRuntime()
    loop = AgentLoop(rt, FakeBookingPlanner(), step_settle_s=0.0, done_hold_s=0.0)

    out1 = asyncio.run(loop.run_goal("Book a train ticket for me", input_source="voice"))
    assert out1 == "interact_open"
    assert loop._pending_workflow_goal == "Book a train ticket for me"

    out2 = asyncio.run(loop.run_goal("New Delhi to Patna", input_source="voice"))
    assert out2 in {"done", "interact_open"}
    assert "Book a train ticket for me" in seen_goals[1]
    assert "New Delhi to Patna" in seen_goals[1]
    # Cleared automatically on verified completion
    assert loop._pending_workflow_goal is None


def test_select_autocomplete_schema_resolution_and_tier() -> None:
    plan = parse_step_plan_payload(
        '{"thought":"Select Patna station","status":"continue","hud_verb":"Selecting Patna",'
        '"action":{"kind":"browser.select_autocomplete","dom_id":4,"query":"Patna","station":"PATNA JN. - PNBE"}}'
    )
    assert plan.action is not None
    assert plan.action.kind == "browser.select_autocomplete"
    assert plan.action.text == "Patna"
    assert plan.action.select_option == "PATNA JN. - PNBE"

    screen = ScreenState(
        window=WindowInfo("Safari", 1, "IRCTC"),
        screen_width=1440,
        screen_height=900,
        elements=[
            UIElement(id=4, role="DOMInput", label="To", x=552, y=416, width=220, height=38, source="dom", dom_id=4),
        ],
    )
    spec = resolve_planned_action(plan.action, screen, plan.hud_verb)
    assert spec.kind == "browser.select_autocomplete"
    assert spec.args["dom_id"] == 4
    assert spec.args["x"] == 552 and spec.args["y"] == 416
    assert spec.args["select_option"] == "PATNA JN. - PNBE"
    assert classify(spec) == Tier.T1

    # Password field still fails closed to Tier 2
    pw_spec = ActionSpec(kind="browser.select_autocomplete", target_role="password", text="secret")
    assert classify(pw_spec) == Tier.T2


def test_dom_prioritization_and_dropdown_option_matching() -> None:
    ax_toolbar = [
        UIElement(id=i, role="AXButton", label=f"Toolbar {i}", x=40 + i * 20, y=42, width=24, height=24)
        for i in range(1, 50)
    ]
    dom_els = [
        UIElement(id=101, role="DOMAlert", label="504 Gateway Timeout", x=1200, y=220, width=260, height=60, source="dom", dom_id=1),
        UIElement(id=102, role="DOMButton", label="English", x=766, y=821, width=80, height=36, source="dom", dom_id=2),
        UIElement(id=103, role="DOMInput", label="To", x=552, y=416, width=220, height=38, source="dom", dom_id=3),
        UIElement(id=104, role="DOMOption", label="SKP - VISAKHAPATNAM", x=552, y=460, width=220, height=32, source="dom", dom_id=4),
        UIElement(id=105, role="DOMOption", label="PATNA JN. - PNBE (BIHAR)", x=552, y=496, width=220, height=32, source="dom", dom_id=5),
    ]
    merged = merge_prioritized_elements(ax_toolbar, dom_els, max_total=45)
    # All DOM alerts, modal buttons, inputs, and options stay in slots 1..5 instead of getting cut off past 45!
    assert [e.label for e in merged[:5]] == [
        "504 Gateway Timeout",
        "English",
        "To",
        "SKP - VISAKHAPATNAM",
        "PATNA JN. - PNBE (BIHAR)",
    ]
    assert merged[0].id == 1 and merged[4].id == 5

    picked = match_dropdown_element(merged, "PATNA JN - PNBE", input_xy=(552, 416))
    assert picked is not None
    assert "PATNA JN" in picked.label


def test_dropdown_matcher_never_hits_new_tab_chrome() -> None:
    elements = [
        UIElement(id=1, role="AXButton", label="New Tab", x=1405, y=59, width=36, height=52),
        UIElement(id=2, role="AXButton", label="SEARCH", x=1096, y=416, width=240, height=81),
        UIElement(id=3, role="AXStaticText", label="From", x=336, y=416, width=45, height=23),
    ]
    # Exact failure from tsk-ab2cd44f step 13: "New Delhi - NDLS" must NEVER match "New Tab"
    assert match_dropdown_element(elements, "New Delhi - NDLS", input_xy=(412, 413)) is None

    # When web AXStaticText renders the actual station suggestion, it matches cleanly
    elements.append(
        UIElement(id=4, role="AXStaticText", label="New Delhi - NDLS", x=412, y=495, width=180, height=26)
    )
    picked = match_dropdown_element(elements, "New Delhi - NDLS", input_xy=(412, 413))
    assert picked is not None
    assert picked.id == 4


def test_url_open_preserves_requested_or_active_browser(monkeypatch) -> None:
    from dot_daemon.os_control import macos as macos_mod
    from dot_daemon.os_control.macos import MacOSAdapter

    planned = PlannedAction(kind="url.open", app="Opera", url="https://www.confirmtkt.com/rbooking-d/")
    screen = ScreenState(window=WindowInfo("Opera", 10, "Claude"), screen_width=1440, screen_height=900, elements=[])
    spec = resolve_planned_action(planned, screen, "Open booking site")
    assert spec.args["app"] == "Opera"
    assert spec.args["url"] == "https://www.confirmtkt.com/rbooking-d/"

    calls: list[list[str]] = []
    monkeypatch.setattr(macos_mod, "_resolve_macos_target", lambda app: (["open", "-a", app], app))
    monkeypatch.setattr(
        macos_mod.subprocess,
        "run",
        lambda cmd, **kwargs: calls.append(list(cmd)),
    )
    monkeypatch.setattr(macos_mod.time, "sleep", lambda _s: None)
    adapter = MacOSAdapter()
    monkeypatch.setattr(adapter, "active_window", lambda: WindowInfo("Opera", 10, "ConfirmTkt"))
    adapter.perform(spec)
    assert calls and calls[0] == ["open", "-a", "Opera", "https://www.confirmtkt.com/rbooking-d/"]

    # Even without explicit `app`, keep active Opera instead of jumping to default Safari
    calls.clear()
    adapter.perform(ActionSpec(kind="url.open", args={"url": "https://www.confirmtkt.com/rbooking-d/"}))
    assert calls and calls[0] == ["open", "-a", "Opera", "https://www.confirmtkt.com/rbooking-d/"]


def test_agent_blocks_coordinate_asking_ask_admin() -> None:
    from types import SimpleNamespace
    from dot_daemon.planner.agent import AgentLoop
    from dot_daemon.safety.tiers import Tier

    class _MockOS:
        def observe_screen(self, include_screenshot: bool = True) -> ScreenState:
            return ScreenState(
                window=WindowInfo("Safari", 1, "ConfirmTkt", domain="confirmtkt.com"),
                screen_width=1440,
                screen_height=900,
                elements=[
                    UIElement(id=1, role="AXStaticText", label="From", x=336, y=416, width=45, height=23),
                    UIElement(id=2, role="AXButton", label="SEARCH", x=1096, y=416, width=240, height=81),
                ],
            )

    class _MockRouter:
        adapter = _MockOS()

        async def execute(self, spec: ActionSpec, keep_acting: bool = True):
            return SimpleNamespace(status="ok", tier=Tier.T1, detail="clicked From")

    class _MockRuntime:
        os_adapter = _MockOS()
        router = _MockRouter()
        tts = None
        state = "ACTING"
        hud = SimpleNamespace(state="ACTING")

        async def set_state(self, state: str, **kwargs) -> None:
            self.state = state
            self.hud.state = state

    class _MockPlanner:
        def __init__(self) -> None:
            self.calls = 0

        async def plan_step(self, goal, screen, history, conversation_context, admin_profile="", **kwargs) -> StepPlan:
            self.calls += 1
            if self.calls == 1:
                return StepPlan(
                    thought="Fields aren't identified, ask admin for coordinates/element IDs",
                    status="ask_admin",
                    hud_verb="awaiting input",
                    detail_message="Please click on the Origin and Destination text fields (or provide their coordinates/element IDs).",
                    choices=["Provide field locations", "Cancel"],
                    needs_attention=True,
                )
            if self.calls == 2:
                return StepPlan(
                    thought="Click From field myself",
                    status="continue",
                    hud_verb="Selecting From",
                    action=PlannedAction(kind="click", element_id=1),
                )
            return StepPlan(
                thought="Completed step",
                status="done",
                hud_verb="All set",
                spoken_summary="From field opened.",
            )

    planner = _MockPlanner()
    loop = AgentLoop(_MockRuntime(), planner, step_settle_s=0.0, headless=True)
    outcome = asyncio.run(loop.run_goal("book a train ticket, date 12dec from delhi to motihari", input_source="text"))
    assert outcome == "done"
    assert planner.calls == 3


def test_reflector_ignores_chrome_new_tab_recovery(tmp_path) -> None:
    from dot_daemon.brain import BrainCortex, ReflectionEngine, StepRecord

    cortex = BrainCortex(tmp_path / "brain.db")
    ref = ReflectionEngine(cortex)
    res = ref.reflect_episode(
        goal="book a train ticket",
        outcome="ask_admin",
        steps=[
            StepRecord(1, "Safari", "confirmtkt.com", "click", "Select origin", "ok", changed=False, detail="click @(735,382)"),
            StepRecord(2, "Safari", "confirmtkt.com", "browser.select_autocomplete", "New Tab", "ok", changed=True, detail="selected autocomplete 'New Tab' @(1405,59)"),
        ],
        duration_ms=1200,
    )
    assert res["lessons_added"] == 0
