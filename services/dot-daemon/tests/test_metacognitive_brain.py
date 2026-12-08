"""End-to-end tests for Dot's 3 Metacognitive Systems & Speed Engine (`v0.6.0`):
1. Sub-Second Pre-Flight Strategy Debate & Mid-Run Tactical Pivot (`strategist.py`)
2. Zero-Latency Expectation vs. Reality Semantic Verifier (`verifier.py`)
3. Async LLM Post-Mortem Self-Critique (`critic.py`)
4. Zero-Screenshot Fast Step-1 & Synapse-Ranked Model Selection
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from dot_daemon.app import create_app
from dot_daemon.brain import (
    BrainCortex,
    PostMortemCritic,
    PreFlightStrategist,
    RecalledWisdom,
    SemanticVerifier,
    StepRecord,
)
from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.planner.agent import AgentLoop
from dot_daemon.planner.providers import GeminiPlanner, build_step_prompt
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec


def test_preflight_strategy_debate_skips_simple_and_debates_complex() -> None:
    async def fake_fast_llm(_sys: str, _usr: str, _timeout: float) -> str:
        return (
            '{"chosen_approach": "Use browser.select_autocomplete on From/To then click Search", '
            '"rejected_naive_approach": "Raw type.text + Enter wipes AJAX station fields", '
            '"likely_trap": "Modal language alert occluding inputs", '
            '"checkpoints": ["Dismiss modal", "Fill NDLS & PNBE", "Search Trains"]}'
        )

    strat = PreFlightStrategist(text_caller=fake_fast_llm)
    empty_wisdom = RecalledWisdom()

    # Simple 8-step commands skip debate (0ms overhead)
    assert not strat.should_debate("Open Safari", empty_wisdom, step_budget=8)
    # Complex 24-step workflows trigger debate
    assert strat.should_debate("Book a train ticket from New Delhi to Patna", empty_wisdom, step_budget=24)
    # 2x+ proven strategy in Brain skips redundant debate
    proven = RecalledWisdom(strategy_hint="url.open -> select_autocomplete (verified 3x on irctc.co.in)")
    assert not strat.should_debate("Book a train ticket from New Delhi to Patna", proven, step_budget=24)

    # Known high-leverage domains (ticket booking) return curated sub-millisecond strategy (0ms network wait!)
    fast_contract = asyncio.run(strat.debate("Book a train ticket from New Delhi to Patna", "Safari", "irctc.co.in", empty_wisdom))
    assert fast_contract.source == "heuristic"
    assert "browser.select_autocomplete" in fast_contract.chosen_approach

    # Unfamiliar complex workflows consult fast-lane LLM debate
    contract = asyncio.run(strat.debate("Open Figma and Notion to sync design tokens", "Finder", None, empty_wisdom))
    assert contract.source == "llm_debate"
    assert len(contract.checkpoints) == 3

    prompt = build_step_prompt(
        "Book a train ticket",
        ScreenState(window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"), screen_width=1440, screen_height=900),
        history=[],
        conversation_context=[],
        strategy_text=contract.format_for_prompt(),
    )
    assert "PRE-FLIGHT STRATEGY CONTRACT (SELF-QUESTIONED PLAN):" in prompt
    assert "Rejected Naive Path:" in prompt

    # Heuristic fallback works in < 1ms when offline
    offline_strat = PreFlightStrategist(text_caller=lambda *_a: asyncio.sleep(0, result=None))
    fb = asyncio.run(offline_strat.debate("Book a train ticket from Delhi to Patna", "Safari", "irctc.co.in", empty_wisdom))
    assert fb.source == "heuristic"
    assert "select_autocomplete" in fb.chosen_approach


def test_semantic_verifier_catches_504_alerts_wrong_dropdown_and_app_focus() -> None:
    verifier = SemanticVerifier()
    prev_screen = ScreenState(
        window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"),
        screen_width=1440,
        screen_height=900,
        elements=[UIElement(1, "DOMInput", "To", 552, 416, 220, 38, value="", source="dom", dom_id=3)],
    )

    # 1. Newly appeared 504 Gateway Timeout alert (even when screen pixels changed!)
    screen_504 = ScreenState(
        window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"),
        screen_width=1440,
        screen_height=900,
        elements=[
            UIElement(1, "DOMAlert", "Http failure response: 504 Gateway Timeout", 1200, 220, 260, 60, source="dom", dom_id=1),
        ],
    )
    r_504 = verifier.verify(
        prev_spec=ActionSpec(kind="click", target_label="English", args={"x": 766, "y": 821}),
        prev_expected_outcome="Language modal closes",
        prev_screen=prev_screen,
        curr_screen=screen_504,
    )
    assert not r_504.matched and r_504.is_error_alert
    assert "504 Gateway Timeout" in r_504.reason

    # 2. Wrong autocomplete station selected ('SKP - VISAKHAPATNAM' instead of 'PATNA JN - PNBE')
    screen_wrong_val = ScreenState(
        window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"),
        screen_width=1440,
        screen_height=900,
        elements=[UIElement(1, "DOMInput", "To", 552, 416, 220, 38, value="SKP - VISAKHAPATNAM", source="dom", dom_id=3)],
    )
    r_wrong = verifier.verify(
        prev_spec=ActionSpec(
            kind="browser.select_autocomplete",
            target_label="To",
            text="Patna",
            args={"dom_id": 3, "x": 552, "y": 416, "select_option": "PATNA JN - PNBE"},
        ),
        prev_expected_outcome="To input holds PATNA JN - PNBE",
        prev_screen=prev_screen,
        curr_screen=screen_wrong_val,
    )
    assert not r_wrong.matched
    assert "SKP - VISAKHAPATNAM" in r_wrong.reason

    # 3. Matching station value passes!
    screen_right_val = ScreenState(
        window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"),
        screen_width=1440,
        screen_height=900,
        elements=[UIElement(1, "DOMInput", "To", 552, 416, 220, 38, value="PATNA JN. - PNBE", source="dom", dom_id=3)],
    )
    r_ok = verifier.verify(
        prev_spec=ActionSpec(
            kind="browser.select_autocomplete",
            target_label="To",
            text="Patna",
            args={"dom_id": 3, "x": 552, "y": 416, "select_option": "PATNA JN - PNBE"},
        ),
        prev_expected_outcome="To input holds PATNA JN - PNBE",
        prev_screen=prev_screen,
        curr_screen=screen_right_val,
    )
    assert r_ok.matched

    # 4. Failed app focus transition
    r_app = verifier.verify(
        prev_spec=ActionSpec(kind="app.open", args={"app": "Opera"}),
        prev_expected_outcome="Opera active",
        prev_screen=prev_screen,
        curr_screen=ScreenState(window=WindowInfo("System Settings", 2, "Microphone"), screen_width=1440, screen_height=900),
    )
    assert not r_app.matched and "opera" in r_app.reason.lower()


def test_agent_loop_triggers_reality_mismatch_and_mid_run_strategy_pivot(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    seen_histories: list[list[str]] = []

    class PivotTestPlanner:
        name = "fake"

        async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str], **_kw) -> StepPlan:
            seen_histories.append(list(history))
            if len(seen_histories) <= 2:
                return StepPlan(
                    thought="Try filling To station",
                    status="continue",
                    hud_verb="Selecting Patna",
                    expected_outcome="To field shows PATNA JN - PNBE",
                    action=PlannedAction(kind="type.text", element_id=1, text="Patna"),
                )
            return StepPlan(
                thought="Pivoted after self-critique",
                status="done",
                hud_verb="Selected Patna",
                self_check="Switched tactic after reality mismatch",
                spoken_summary="All set, Patna selected.",
            )

    rt = DotRuntime()
    rt.router.adapter.observe_screen = lambda _shot=True: ScreenState(  # type: ignore[method-assign]
        window=WindowInfo("Safari", 1, "IRCTC", domain="irctc.co.in"),
        screen_width=1440,
        screen_height=900,
        elements=[UIElement(1, "DOMInput", "To", 552, 416, 220, 38, value="SKP - VISAKHAPATNAM", source="dom", dom_id=1)],
    )
    rt.router.adapter.perform = lambda _spec: "typed 5 chars"  # type: ignore[method-assign]

    async def fake_pivot_llm(_sys: str, _usr: str, _t: float) -> str:
        return "Clear the To input with browser.select_autocomplete instead of appending with type.text."

    strategist = PreFlightStrategist(text_caller=fake_pivot_llm)
    loop = AgentLoop(rt, PivotTestPlanner(), brain=cortex, strategist=strategist, step_settle_s=0.0, done_hold_s=0.0)
    out = asyncio.run(loop.run_goal("Book train ticket from Delhi to Patna", input_source="typed"))
    assert out in {"done", "interact_open"}
    assert any("REALITY_MISMATCH:" in h for h in seen_histories[1])
    assert any("STRATEGY PIVOT (SELF-CRITIQUE):" in h for h in seen_histories[2])


def test_post_mortem_self_critique_skips_clean_wins_and_learns_from_cancelled_or_clumsy_runs(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    llm_calls = 0

    async def fake_critic_llm(_sys: str, _usr: str, _t: float) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return (
            '{"root_cause": "Repeatedly clicked Claude Reply coordinates instead of using browser.dom_type", '
            '"optimal_shortcut": "Switch to Opera and call browser.dom_type directly on Reply input in 2 steps", '
            '"lessons": [{"polarity": "do", "action_kind": "browser.dom_type", "target_hint": "Reply", '
            '"rule": "Use browser.dom_type with submit_after_typing=true directly on Claude Reply input."}], '
            '"optimal_steps": ["app.open(Opera)", "browser.dom_type(Reply)"]}'
        )

    critic = PostMortemCritic(cortex, text_caller=fake_critic_llm)

    # Clean 2-step win -> 0 API tokens spent!
    clean_steps = [
        StepRecord(1, "Opera", "claude.ai", "app.open", "Opera", "ok"),
        StepRecord(2, "Opera", "claude.ai", "browser.dom_type", "Reply", "ok", changed=True),
    ]
    assert not critic.should_critique(outcome="done", steps=clean_steps, mismatch_count=0)
    assert asyncio.run(critic.critique_and_learn(goal="Say hello to Claude", outcome="done", steps=clean_steps)) is None
    assert llm_calls == 0

    # Cancelled 6-step clumsy run -> triggers self-critique and upgrades brain.db!
    clumsy_steps = [
        StepRecord(1, "Opera", "claude.ai", "app.open", "Opera", "ok"),
        StepRecord(2, "Opera", "claude.ai", "click", "Reply", "ok", changed=False),
        StepRecord(3, "Opera", "claude.ai", "click", "Reply", "ok", changed=True),
        StepRecord(4, "Opera", "claude.ai", "click", "Reply", "ok", changed=False),
    ]
    res = asyncio.run(
        critic.critique_and_learn(
            goal="chat with Claude AI in Opera",
            outcome="cancelled",
            steps=clumsy_steps,
            mismatch_reasons=["Input remained empty"],
        )
    )
    assert llm_calls == 1
    assert res is not None and res["saved_lessons"] == 1

    rt = DotRuntime()
    rt._brain = cortex  # type: ignore[attr-defined]
    with TestClient(create_app(runtime=rt)) as client:
        data = client.get("/brain/summary").json()
        assert data["critique_count"] == 1
        assert "browser.dom_type" in data["critiques"][0]["optimal_shortcut"]
        assert data["strategy_count"] == 1


def test_speed_engine_skips_step1_screenshot_on_fast_lane_and_ranks_fastest_synapse(tmp_path: Path) -> None:
    shot_flags: list[bool] = []

    class FastDonePlanner:
        name = "fast"

        async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str], **_kw) -> StepPlan:
            return StepPlan(
                thought="Open Opera directly",
                status="done",
                hud_verb="Opening Opera",
                action=PlannedAction(kind="app.open", app="Opera"),
            )

    rt = DotRuntime()

    def track_observe(include_screenshot: bool = True) -> ScreenState:
        shot_flags.append(include_screenshot)
        return ScreenState(window=WindowInfo("Finder", 1, "Desktop"), screen_width=1440, screen_height=900)

    rt.router.adapter.observe_screen = track_observe  # type: ignore[method-assign]
    rt.router.adapter.perform = lambda _spec: "opened Opera"  # type: ignore[method-assign]

    loop = AgentLoop(rt, FastDonePlanner(), step_settle_s=0.0, done_hold_s=0.0)
    asyncio.run(loop.run_goal("open Opera", input_source="voice"))
    assert shot_flags == [False]  # Saved ~650ms screenshot capture + JPEG resize!

    # Synapse ranking promotes 1.1s fast model ahead of slow 7.5s model
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    cortex.record_synapse_result(provider="gemini", model="gemini-3.5-flash-lite", ok=False, latency_ms=7500)
    cortex.record_synapse_result(provider="gemini", model="gemini-3.1-flash-lite", ok=True, latency_ms=1100)
    cortex.record_synapse_result(provider="gemini", model="gemini-3.1-flash-lite", ok=True, latency_ms=1050)
    gem = GeminiPlanner(api_key="test", brain=cortex)
    assert gem._candidate_models()[0] == "gemini-3.1-flash-lite"
