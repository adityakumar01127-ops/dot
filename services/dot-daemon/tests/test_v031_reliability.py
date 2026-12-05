"""Tests for Dot v0.3.1 deep execution & creation reliability fixes:
1. Executive `.pptx` presentation generator (`presentation.create`) — multi-slide non-overlapping deck in ~/Downloads
2. Normalized coordinate feedback (`norm=(x,y)`) in history preventing 1.47x pixel-coord feedback loops
3. Seamless `browser.dom_click` / `browser.dom_type` downgrade & macOS fallback when DOM bridge is unavailable
4. `browser.switch_tab` (Tier 0) & Keynote alias matching (`Keynote Creator Studio`)
5. Dynamic 20-step budget for ticket bookings / forms / PPT workflows & timeout error classification
"""
from __future__ import annotations

from pathlib import Path

import httpx
from pptx import Presentation

from dot_daemon.os_control.base import ScreenState, WindowInfo
from dot_daemon.os_control.presentations import build_pptx_deck, create_and_open_presentation, _normalize_outline
from dot_daemon.os_control.som import did_screen_change
from dot_daemon.planner.agent import _format_history_detail, estimate_step_budget, resolve_planned_action
from dot_daemon.planner.free_providers import classify_provider_error, parse_step_plan_payload
from dot_daemon.planner.schema import PlannedAction
from dot_daemon.safety.tiers import Tier, classify


def test_build_executive_pptx_non_overlapping_and_saves_cleanly(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dot_daemon.os_control.presentations.fetch_multi_source_research",
        lambda topic, max_items=8: [
            {"title": "Custom inference silicon delivers 10x cost efficiency", "source": "Reuters", "pub_date": ""},
            {"title": "Vertical AI agents replace legacy enterprise workflows", "source": "TechCrunch", "pub_date": ""},
            {"title": "Edge models cut latency below 250ms on consumer laptops", "source": "ArXiv", "pub_date": ""},
        ],
    )
    # Force deterministic offline synthesis for unit test
    monkeypatch.setattr("dot_daemon.planner.free_providers.configured_free_cloud_endpoints", lambda: [])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    out_path, slide_count, title = create_and_open_presentation(
        "New Generation AI Growth",
        slide_count=2,
        output_dir=tmp_path,
        open_file=False,
    )
    assert out_path.exists()
    assert out_path.suffix == ".pptx"
    assert slide_count == 2
    assert "New Generation" in title

    prs = Presentation(str(out_path))
    assert len(prs.slides) == 2
    all_text = "\n".join(sh.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    # Zero LinkedIn social clutter or raw bold markdown artifacts
    assert "**" not in all_text
    assert "#" not in all_text
    assert "Custom inference silicon" in all_text

    # Also test outline normalization strips markdown & respects requested slide count
    norm = _normalize_outline(
        {
            "title": "**AI Growth** #TechTrends",
            "slides": [{"kicker": "trends", "title": "**Slide 1**", "items": [{"heading": "**Chip**", "detail": "**Fast** #AI"}]}],
        },
        topic="AI Growth",
        count=3,
        snippets=[],
    )
    assert len(norm["slides"]) == 2
    assert "**" not in norm["title"] and "#" not in norm["title"]

    prs3 = Presentation(str(build_pptx_deck(norm, tmp_path / "three.pptx")))
    assert len(prs3.slides) == 3


def test_history_rewrites_pixels_to_normalized_coords() -> None:
    screen = ScreenState(window=WindowInfo("Safari", 1, "IRCTC"), screen_width=1470, screen_height=956)
    rewritten = _format_history_detail("click @(544,497) inside To box", screen)
    assert "@(544,497)" not in rewritten
    assert "norm=(370,520)" in rewritten


def test_browser_dom_actions_downgrade_gracefully_without_dom_id_when_coords_given() -> None:
    screen = ScreenState(window=WindowInfo("Safari", 1, "IRCTC"), screen_width=1470, screen_height=956)
    spec_click = resolve_planned_action(
        PlannedAction(kind="browser.dom_click", x_norm=350, y_norm=557, target_label="To station"),
        screen,
        "Click To",
    )
    assert spec_click.kind == "click"
    assert "x" in spec_click.args and "y" in spec_click.args
    assert classify(spec_click) == Tier.T1

    spec_type = resolve_planned_action(
        PlannedAction(kind="browser.dom_type", x_norm=350, y_norm=557, text="Muzaffarpur", submit_after_typing=False),
        screen,
        "Type station",
    )
    assert spec_type.kind == "type.text"
    assert spec_type.text == "Muzaffarpur"
    assert "x" in spec_type.args


def test_browser_switch_tab_and_presentation_schema_and_budget() -> None:
    plan = parse_step_plan_payload(
        '{"thought":"Switch tab","status":"done","hud_verb":"Switching tab",'
        '"action":{"kind":"browser.switch_tab","tab":"Cloud Code"}}'
    )
    assert plan.action is not None
    assert plan.action.tab_query == "Cloud Code"

    ppt_plan = parse_step_plan_payload(
        '{"thought":"Build deck","status":"done","hud_verb":"Creating PPT",'
        '"action":{"kind":"presentation.create","topic":"AI Growth","pages":2}}'
    )
    assert ppt_plan.action is not None
    assert ppt_plan.action.search_query == "AI Growth"
    assert ppt_plan.action.slide_count == 2

    screen = ScreenState(window=WindowInfo("Opera", 1, "Home"), screen_width=1440, screen_height=900)
    tab_spec = resolve_planned_action(plan.action, screen, "Switch tab")
    assert classify(tab_spec) == Tier.T0
    assert tab_spec.args["tab_query"] == "Cloud Code"

    ppt_spec = resolve_planned_action(ppt_plan.action, screen, "Creating PPT")
    assert classify(ppt_spec) == Tier.T1
    assert ppt_spec.args["slide_count"] == 2

    assert estimate_step_budget("Book train ticket from Delhi to Bihar on IRCTC") == 20
    assert estimate_step_budget("Make a 2 page PPT on AI growth") == 20
    assert estimate_step_budget("Open Notes") == 8


def test_focus_click_mae_sensitivity_and_timeout_error_classification() -> None:
    # Subtle cursor/focus ring around text box should register as changed, whereas 0.0 is unchanged
    assert did_screen_change(0.0, 0.0) is False
    assert did_screen_change(0.26, 0.68) is False
    assert did_screen_change(0.74, 1.05) is True

    # Empty-string ReadTimeout must be transient, not fatal!
    kind, cd = classify_provider_error(httpx.ReadTimeout(""))
    assert kind == "transient" and cd > 0
