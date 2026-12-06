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
from dot_daemon.planner.schema import StepPlan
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
