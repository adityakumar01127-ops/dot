"""Tests for Compound Research-to-Post Workflows & Dynamic Multi-App Step Budget."""
from __future__ import annotations

import asyncio

from dot_daemon.os_control.null import NullAdapter
from dot_daemon.os_control.research import _format_fallback_draft, parse_google_news_rss
from dot_daemon.planner.agent import AgentLoop, estimate_step_budget
from dot_daemon.planner.free_providers import parse_step_plan_payload
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec, Tier, classify


def test_parse_google_news_rss_and_fallback_draft():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>AI Agents Reach Production Scale</title><source>TechNews</source><pubDate>Fri, 04 Dec 2026</pubDate></item>
      <item><title>Open-Weights Vision Models Drop Latency 50%</title><source>AI Daily</source><pubDate>Thu, 03 Dec 2026</pubDate></item>
    </channel></rss>"""
    items = parse_google_news_rss(xml, max_items=5)
    assert len(items) == 2
    assert items[0]["title"] == "AI Agents Reach Production Scale"
    assert items[0]["source"] == "TechNews"

    assert parse_google_news_rss("<broken xml") == []
    draft = _format_fallback_draft("AI Agents", "linkedin", items)
    assert "AI Agents Reach Production Scale" in draft
    assert "#AI" in draft


def test_estimate_step_budget_scales_for_compound_workflows():
    assert estimate_step_budget("open Safari") == 8
    assert estimate_step_budget("open Safari", base_max=2) == 2
    assert estimate_step_budget(
        "use chatgpt and do research on ai topic in recent time and then copy paste it on linkedin and post it"
    ) == 20
    assert estimate_step_budget("open Notion and Slack to sync notes") == 20


def test_compound_workflow_tiers_and_alias_normalization():
    assert classify(ActionSpec(kind="content.research_draft", args={"query": "AI", "platform": "linkedin"})) == Tier.T0
    assert classify(ActionSpec(kind="social.compose", args={"platform": "linkedin"})) == Tier.T1
    assert classify(ActionSpec(kind="click", target_label="Post")) == Tier.T2

    p = parse_step_plan_payload(
        '{"thought":"draft post","status":"continue","hud_verb":"Drafting post",'
        '"action":{"kind":"content.research_draft","topic":"AI agents","platform":"linkedin"}}'
    )
    assert p.action is not None
    assert p.action.search_query == "AI agents"
    assert p.action.target_platform == "linkedin"


async def test_research_compose_and_tier2_post_gate_end_to_end():
    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    steps = [
        StepPlan(
            thought="Research recent AI news and draft LinkedIn post",
            status="continue",
            hud_verb="Researching AI",
            action=PlannedAction(kind="content.research_draft", search_query="recent AI breakthroughs", target_platform="linkedin"),
        ),
        StepPlan(
            thought="Open LinkedIn composer and paste draft",
            status="continue",
            hud_verb="Staging on LinkedIn",
            action=PlannedAction(kind="social.compose", target_platform="linkedin"),
        ),
        StepPlan(
            thought="Click Post button (Tier 2 gate)",
            status="continue",
            hud_verb="Posting to LinkedIn",
            action=PlannedAction(kind="click", x_norm=800, y_norm=800, target_label="Post", require_confirmation=True),
        ),
        StepPlan(
            thought="Published after Admin approval",
            status="done",
            hud_verb="Posted on LinkedIn",
            spoken_summary="Your LinkedIn post is live.",
        ),
    ]
    idx = 0

    class ScriptedPlanner:
        name = "scripted"

        async def plan_step(self, goal, screen, history, ctx, admin_profile=""):
            nonlocal idx
            p = steps[min(idx, len(steps) - 1)]
            idx += 1
            return p

    loop = AgentLoop(rt, ScriptedPlanner(), step_settle_s=0.0, done_hold_s=0.0)
    task = asyncio.create_task(loop.run_goal("research AI and post on linkedin"))

    # Wait until Dot reaches the Tier 2 CONFIRM gate on the "Post" click
    for _ in range(40):
        if rt.hud.state == "CONFIRM" and rt.gate.pending_ids:
            break
        await asyncio.sleep(0.01)

    assert rt.hud.state == "CONFIRM"
    assert len(adapter.performed) == 2  # research_draft + social.compose ran; Post is gated!
    assert [a.kind for a in adapter.performed] == ["content.research_draft", "social.compose"]

    # Approve the Tier 2 gate -> Post executes and completes!
    rt.gate.resolve(rt.gate.pending_ids[0], True)
    outcome = await task
    assert outcome == "done"
    assert [a.kind for a in adapter.performed] == ["content.research_draft", "social.compose", "click"]
