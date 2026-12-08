"""Tests for Dot's Booking, Food/Shopping Ordering, Deep Research, and Web App Mastery (`web_atlas` + `actions` batching)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from dot_daemon.blackboard import BlackboardStore
from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.web_atlas import (
    build_cross_platform_compare_urls,
    build_direct_search_url,
    detect_goal_category,
    format_atlas_hint,
)
from dot_daemon.os_control.web_engine import classify_research_domain, parallel_web_research
from dot_daemon.planner.agent import AgentLoop, estimate_step_budget
from dot_daemon.planner.free_providers import parse_step_plan_payload
from dot_daemon.planner.providers import build_step_prompt
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify
from dot_daemon.scheduler import classify_goal_execution_mode


def test_web_atlas_specialists_direct_urls_and_budget() -> None:
    assert detect_goal_category("Book a movie ticket for Pushpa 2") == "cinema"
    assert detect_goal_category("Order biryani on Swiggy or Zomato") == "food"
    assert detect_goal_category("Buy black denim jacket from Amazon or Flipkart") == "shopping"
    assert detect_goal_category("Book an Uber cab to airport") == "cab"
    assert detect_goal_category("Book flight from Delhi to Mumbai") == "flight"

    assert build_direct_search_url("amazon", "Sony XM5") == "https://www.amazon.in/s?k=Sony+XM5"
    assert build_direct_search_url("flipkart", "iPhone 16") == "https://www.flipkart.com/search?q=iPhone+16"
    assert build_direct_search_url("swiggy", "paneer tikka") == "https://www.swiggy.com/search?query=paneer+tikka"
    assert "google.com/travel/flights?q=" in (build_direct_search_url("google flights", "Delhi to Goa") or "")

    assert estimate_step_budget("Order pizza from Swiggy") == 24
    assert estimate_step_budget("Book 2 movie tickets on BookMyShow") == 24
    assert classify_goal_execution_mode("Order shoes from Amazon and compare price on Flipkart") == "gui"

    # Prompt injection adds specialist hint ONLY when relevant
    sw_prompt = build_step_prompt(
        "Order paneer butter masala",
        ScreenState(window=WindowInfo("Opera", 1, "Swiggy", domain="swiggy.com"), screen_width=1440, screen_height=900),
        history=[],
        conversation_context=[],
    )
    assert "WEB SPECIALIST (Swiggy Food Delivery" in sw_prompt
    assert "Proceed to Pay" in sw_prompt

    plain_prompt = build_step_prompt(
        "Open Notes",
        ScreenState(window=WindowInfo("Finder", 1, "Desktop"), screen_width=1440, screen_height=900),
        history=[],
        conversation_context=[],
    )
    assert "WEB SPECIALIST" not in plain_prompt


def test_payment_and_booking_buttons_strictly_gate_at_tier2() -> None:
    for label in (
        "Proceed to Pay",
        "Place Your Order",
        "Complete Booking",
        "Request Uber",
        "Pay via UPI",
        "Book Now",
    ):
        assert classify(ActionSpec(kind="click", target_label=label, args={"x": 500, "y": 500})) == Tier.T2


def test_topic_routed_deep_research_uses_hn_github_arxiv_and_compare_portals(monkeypatch) -> None:
    assert classify_research_domain("Compare latest LLM agent papers on ArXiv and GitHub") == "tech_science"
    assert classify_research_domain("Compare price of iPhone 16 across Amazon and Flipkart") == "comparison"

    monkeypatch.setattr("dot_daemon.os_control.web_engine.search_duckduckgo_urls", lambda q, max_urls=4: [("Example", "https://example.com")])
    monkeypatch.setattr("dot_daemon.os_control.web_engine._fetch_html_url", lambda url, timeout=4.0: "<html><title>Benchmark</title><body><p>Detailed latency and accuracy benchmark results for local agents.</p></body></html>")
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_recent_topic_snippets", lambda q, max_items=5: [])
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_wikipedia_facts", lambda q, max_items=3: [])
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_duckduckgo_instant", lambda q: ["Local OS agents reduce latency."])
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_hackernews_snippets", lambda q, max_items=4: ["Show HN: Dot OS Agent (320 pts)"])
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_github_repos", lambda q, max_items=3: ["adityakumar/dot (500★): Autonomous OS agent"])
    monkeypatch.setattr("dot_daemon.os_control.web_engine.fetch_arxiv_papers", lambda q, max_items=3: ["[2026-11-01] Grounded OS Agents"])

    bb = BlackboardStore()
    res = parallel_web_research("Research AI agent papers on arxiv and github", blackboard=bb)
    assert res["domain_kind"] == "tech_science"
    assert "TECHNICAL DISCUSSIONS (HN):" in res["compiled_text"]
    assert "TOP GITHUB REPOS:" in res["compiled_text"]
    assert "ARXIV PAPERS:" in res["compiled_text"]

    cmp_urls = build_cross_platform_compare_urls("Order Sony WH-1000XM5 headphones")
    assert any("amazon.in" in u for _, u in cmp_urls)
    assert any("flipkart.com" in u for _, u in cmp_urls)


def test_multi_action_batching_executes_form_in_one_turn_and_respects_tier2_gate() -> None:
    payload = parse_step_plan_payload(
        '{"thought":"Fill route and click search","status":"continue","hud_verb":"Searching trains",'
        '"actions":['
        '{"kind":"browser.select_autocomplete","dom_id":1,"text":"Delhi","select_option":"NEW DELHI - NDLS"},'
        '{"kind":"browser.select_autocomplete","dom_id":2,"text":"Patna","select_option":"PATNA JN - PNBE"},'
        '{"kind":"click","dom_id":3,"target_label":"Search"}'
        ']}'
    )
    assert payload.actions is not None and len(payload.actions) == 3

    calls = 0
    executed_kinds: list[str] = []

    class BatchPlanner:
        name = "batch"

        async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str], **_kw) -> StepPlan:
            nonlocal calls
            calls += 1
            if calls == 1:
                return payload
            return StepPlan(
                thought="All results loaded",
                status="done",
                hud_verb="Results ready",
                spoken_summary="Here are the top 3 options.",
            )

    rt = DotRuntime()
    rt.router.adapter.observe_screen = lambda _shot=True: ScreenState(  # type: ignore[method-assign]
        window=WindowInfo("Safari", 1, "ConfirmTkt", domain="confirmtkt.com"),
        screen_width=1440,
        screen_height=900,
        elements=[
            UIElement(1, "DOMInput", "From", 300, 300, 180, 36, source="dom", dom_id=1),
            UIElement(2, "DOMInput", "To", 500, 300, 180, 36, source="dom", dom_id=2),
            UIElement(3, "DOMButton", "Search", 700, 300, 120, 36, source="dom", dom_id=3),
        ],
    )
    rt.router.adapter.perform = lambda spec: (executed_kinds.append(spec.kind) or f"ok {spec.kind}")  # type: ignore[method-assign]

    loop = AgentLoop(rt, BatchPlanner(), step_settle_s=0.0, done_hold_s=0.0)
    out = asyncio.run(loop.run_goal("Book train from Delhi to Patna", input_source="typed"))
    assert out in {"done", "interact_open"}
    assert calls == 2
    assert executed_kinds == ["browser.select_autocomplete", "browser.select_autocomplete", "click"]

    # Security check: Tier 2 action inside a batch MUST trigger CONFIRM and halt remaining actions when denied
    pay_batch = StepPlan(
        thought="Add to cart then pay",
        status="continue",
        hud_verb="Checkout",
        actions=[
            PlannedAction(kind="click", element_id=1, target_label="Add to Cart"),
            PlannedAction(kind="click", element_id=3, target_label="Proceed to Pay"),
        ],
    )

    class DeniedConfirmPlanner:
        name = "pay"

        async def plan_step(self, *_a, **_kw) -> StepPlan:
            return pay_batch

    rt2 = DotRuntime()
    performed2: list[str] = []
    rt2.router.adapter.observe_screen = rt.router.adapter.observe_screen  # type: ignore[method-assign]
    rt2.router.adapter.perform = lambda spec: (performed2.append(spec.target_label or "") or "ok")  # type: ignore[method-assign]

    from dot_daemon.safety.gate import Decision

    async def fake_request(spec, on_prompt=None):
        return Decision.DENIED

    rt2.router.gate.request = fake_request  # type: ignore[method-assign]

    loop2 = AgentLoop(rt2, DeniedConfirmPlanner(), step_settle_s=0.0, done_hold_s=0.0)
    out2 = asyncio.run(loop2.run_goal("Order shoes", input_source="typed"))
    assert out2 == "denied"
    assert len(performed2) == 1 and "Add to Cart" in performed2[0]  # "Proceed to Pay" was blocked by Tier 2!
