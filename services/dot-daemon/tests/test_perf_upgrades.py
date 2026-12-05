"""Unit tests for Dot performance, caching, pooling, and reliability upgrades."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np

from dot_daemon import trace as trace_mod
from dot_daemon.audio.pipeline import _concat_samples, _frame_rms
from dot_daemon.os_control import macos as macos_mod
from dot_daemon.os_control.null import NullAdapter
from dot_daemon.planner.providers import (
    FALLBACK_GEMINI_MODELS,
    FreeCascadePlanner,
    GeminiPlanner,
    _get_shared_http_client,
)
from dot_daemon.planner.schema import PlannedAction, StepPlan


def test_discover_apps_caches_and_handles_permission_error(tmp_path: Path, monkeypatch):
    app_dir = tmp_path / "Applications"
    (app_dir / "Photos.app" / "Contents" / "Nested.app").mkdir(parents=True)
    blocked_dir = tmp_path / "Blocked"
    blocked_dir.mkdir()

    real_scandir = macos_mod.os.scandir
    scan_calls = 0

    def fake_scandir(path):
        nonlocal scan_calls
        scan_calls += 1
        if Path(path) == blocked_dir:
            raise PermissionError("sandbox blocked")
        return real_scandir(path)

    mdfind_calls = 0

    def fake_run(cmd, **kw):
        nonlocal mdfind_calls
        mdfind_calls += 1
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(macos_mod, "_APP_DIRS", (blocked_dir, app_dir))
    monkeypatch.setattr(macos_mod.os, "scandir", fake_scandir)
    monkeypatch.setattr(macos_mod.subprocess, "run", fake_run)
    macos_mod._APP_CACHE.clear()
    macos_mod._APP_CACHE_TS = 0.0

    first = macos_mod._discover_apps(force_refresh=True)
    assert "photos" in first
    assert "nested" not in first  # never descended into Photos.app/Contents/
    assert mdfind_calls == 1
    first_scans = scan_calls

    # Second call within TTL must hit cache (zero disk scans, zero mdfind calls)
    second = macos_mod._discover_apps()
    assert second == first
    assert mdfind_calls == 1
    assert scan_calls == first_scans


async def test_cascade_skips_gemini_immediately_when_all_models_cooling_down(monkeypatch):
    for var in (
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "GITHUB_TOKEN", "GITHUB_MODELS_KEY",
        "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "DOT_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DOT_LOCAL_FALLBACK", "0")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")

    gem = GeminiPlanner(api_key="fake_gem")
    future = time.monotonic() + 120.0
    for m in (gem.model, *FALLBACK_GEMINI_MODELS):
        gem._cooldown_until[m] = future
    assert gem.all_models_cooling_down() is True

    gemini_calls = 0

    async def should_not_be_called(*args, **kwargs):
        nonlocal gemini_calls
        gemini_calls += 1
        raise AssertionError("Gemini should have been skipped while all models are cooling down")

    monkeypatch.setattr(gem, "plan_step", should_not_be_called)

    async def fake_post(self, url, headers=None, json=None):
        plan = StepPlan(
            thought="fast groq path",
            status="continue",
            hud_verb="Opening Safari",
            action=PlannedAction(kind="app.open", app="Safari"),
        )
        return SimpleNamespace(
            status_code=200,
            text="",
            json=lambda: {"choices": [{"message": {"content": plan.model_dump_json()}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    cascade = FreeCascadePlanner(gemini=gem)
    plan = await cascade.plan_step("open Safari", NullAdapter().observe_screen(), [], [])
    assert gemini_calls == 0
    assert plan.action is not None and plan.action.app == "Safari"
    assert cascade.last_provider_used.startswith("groq:")


async def test_shared_http_client_reuses_pool_per_loop():
    c1 = _get_shared_http_client()
    c2 = _get_shared_http_client()
    assert c1 is c2


def test_trace_skips_default_file_under_pytest_and_rotates_custom(tmp_path: Path, monkeypatch):
    # Under pytest without DOT_TRACE_PATH, _resolve_trace_path() returns None
    monkeypatch.delenv("DOT_TRACE_PATH", raising=False)
    assert trace_mod._resolve_trace_path() is None

    # With DOT_TRACE_PATH set, log_trace writes and trims when exceeding MAX_TRACE_BYTES
    custom = tmp_path / "trace.jsonl"
    monkeypatch.setenv("DOT_TRACE_PATH", str(custom))
    monkeypatch.setattr(trace_mod, "MAX_TRACE_BYTES", 200)
    monkeypatch.setattr(trace_mod, "TRIM_KEEP_BYTES", 100)

    for i in range(10):
        trace_mod.log_trace("perf_test", idx=i, payload="x" * 40)

    assert custom.exists()
    assert custom.stat().st_size < 350


def test_vectorized_audio_helpers_match_python_lists():
    arr1 = np.array([0.1, -0.2, 0.3, -0.4], dtype=np.float32)
    arr2 = np.array([0.5, -0.5], dtype=np.float32)
    rms_np = _frame_rms(arr1)
    rms_py = _frame_rms(arr1.tolist())
    assert abs(rms_np - rms_py) < 1e-6

    flat_np = _concat_samples([arr1, arr2])
    flat_py = _concat_samples([arr1.tolist(), arr2.tolist()])
    assert len(flat_np) == len(flat_py) == 6
    assert all(abs(a - b) < 1e-6 for a, b in zip(flat_np, flat_py))


async def test_cascade_routes_text_steps_to_groq_fast_lane_and_vision_steps_to_gemini(monkeypatch):
    for var in (
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "GITHUB_TOKEN", "GITHUB_MODELS_KEY",
        "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "DOT_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DOT_LOCAL_FALLBACK", "0")
    monkeypatch.setenv("GEMINI_API_KEY", "fake_gem")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")

    gem = GeminiPlanner(api_key="fake_gem")
    gem_calls = 0

    async def fake_gem_plan(goal, screen, history, ctx, admin_profile=""):
        nonlocal gem_calls
        gem_calls += 1
        gem.last_model_used = "gemini-3.5-flash-lite"
        return StepPlan(
            thought="vision step",
            status="continue",
            hud_verb="Clicking icon",
            action=PlannedAction(kind="click", x_norm=500, y_norm=500),
        )

    monkeypatch.setattr(gem, "plan_step", fake_gem_plan)

    async def fake_post(self, url, headers=None, json=None):
        plan = StepPlan(
            thought="fast groq text step",
            status="continue",
            hud_verb="Opening Photos",
            action=PlannedAction(kind="app.open", app="Photos"),
        )
        return SimpleNamespace(
            status_code=200,
            text="",
            json=lambda: {"choices": [{"message": {"content": plan.model_dump_json()}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    cascade = FreeCascadePlanner(gemini=gem)

    # 1. Text/AX-only step (no screenshot) -> Groq fast-lane, 0 Gemini calls
    text_screen = NullAdapter().observe_screen(include_screenshot=False)
    res_text = await cascade.plan_step("open Photos", text_screen, [], [])
    assert gem_calls == 0
    assert cascade.last_provider_used.startswith("groq:")
    assert res_text.action is not None and res_text.action.app == "Photos"

    # 2. Vision step (screenshot attached) -> Gemini first
    vision_screen = NullAdapter().observe_screen(include_screenshot=False)
    vision_screen.screenshot_jpeg_b64 = "ZmFrZQ=="
    res_vis = await cascade.plan_step("click red play button", vision_screen, [], [])
    assert gem_calls == 1
    assert cascade.last_provider_used == "gemini:gemini-3.5-flash-lite"
    assert res_vis.action is not None and res_vis.action.kind == "click"


def test_parse_step_plan_normalizes_openai_field_aliases():
    from dot_daemon.planner.free_providers import parse_step_plan_payload

    raw_app = '{"thought":"open safari","status":"done","hud_verb":"Opening Safari","action":{"kind":"app.open","app_name":"Safari"}}'
    p1 = parse_step_plan_payload(raw_app)
    assert p1.action is not None and p1.action.app == "Safari"

    raw_nested = '{"thought":"search yt","status":"continue","hud_verb":"Searching","action":{"kind":"web.search","args":{"site":"youtube","query":"Godzilla"}}}'
    p2 = parse_step_plan_payload(raw_nested)
    assert p2.action is not None and p2.action.search_site == "youtube" and p2.action.search_query == "Godzilla"


async def test_agent_loop_executes_action_attached_to_done_status():
    from dot_daemon.planner.agent import AgentLoop
    from dot_daemon.runtime import DotRuntime

    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)

    class OneShotDonePlanner:
        name = "oneshot"

        async def plan_step(self, goal, screen, history, ctx, admin_profile=""):
            return StepPlan(
                thought="Open YouTube directly",
                status="done",
                hud_verb="Opening YouTube",
                spoken_summary="Opening YouTube.",
                action=PlannedAction(kind="url.open", url="https://www.youtube.com"),
            )

    loop = AgentLoop(rt, OneShotDonePlanner(), step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("open YouTube")
    assert outcome == "done"
    assert len(adapter.performed) == 1
    assert adapter.performed[0].kind == "url.open"
    assert adapter.performed[0].args["url"] == "https://www.youtube.com"


def test_pick_first_video_element_skips_youtube_sidebar_subscriptions():
    from dot_daemon.os_control.base import UIElement

    els = [
        UIElement(id=1, role="AXLink", label="Home", x=36, y=221, width=120, height=36),
        UIElement(id=2, role="AXLink", label="Subscriptions", x=36, y=300, width=140, height=36),
        UIElement(id=3, role="AXLink", label="Avengers Doomsday Official Teaser Trailer", x=520, y=320, width=420, height=28),
    ]
    picked = macos_mod.MacOSAdapter._pick_first_video_element(els, 1440, 900)
    assert picked is not None
    assert picked.id == 3


async def test_agent_loop_breaks_identical_repeat_action_loop():
    from dot_daemon.planner.agent import AgentLoop
    from dot_daemon.runtime import DotRuntime

    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    calls = 0

    class StuckPlanner:
        name = "stuck"

        async def plan_step(self, goal, screen, history, ctx, admin_profile=""):
            nonlocal calls
            calls += 1
            return StepPlan(
                thought="try again",
                status="continue",
                hud_verb="Playing first video",
                action=PlannedAction(kind="browser.play_first"),
            )

    loop = AgentLoop(rt, StuckPlanner(), step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("play the first video")
    assert outcome == "interact_open"
    assert calls == 3  # stopped cleanly at 3 instead of burning all 8 steps


def test_text_fast_lane_heuristic_preserves_vision_for_visual_goals():
    from dot_daemon.planner.providers import _prefers_text_fast_lane

    assert _prefers_text_fast_lane("Open Safari", has_image=True, history=[]) is True
    assert _prefers_text_fast_lane("Search Godzilla on YouTube", has_image=True, history=[]) is True
    assert _prefers_text_fast_lane("Click the red button", has_image=True, history=[]) is False
    assert _prefers_text_fast_lane("Open WhatsApp on iPhone", has_image=True, history=[]) is False
    assert _prefers_text_fast_lane("Open Safari", has_image=True, history=["step 1 done"]) is False


async def test_agent_loop_breaks_jittery_near_duplicate_click_loop():
    from dot_daemon.planner.agent import AgentLoop
    from dot_daemon.runtime import DotRuntime

    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    coords = [(243, 823), (243, 823), (240, 820), (241, 821)]
    calls = 0

    class JitterClickPlanner:
        name = "jitter"

        async def plan_step(self, goal, screen, history, ctx, admin_profile=""):
            nonlocal calls
            xn, yn = coords[min(calls, len(coords) - 1)]
            calls += 1
            return StepPlan(
                thought="click search bar",
                status="continue",
                hud_verb="Searching",
                action=PlannedAction(kind="click", x_norm=xn, y_norm=yn),
            )

    loop = AgentLoop(rt, JitterClickPlanner(), step_settle_s=0.0, done_hold_s=0.0)
    outcome = await loop.run_goal("open whatsapp business")
    assert outcome == "interact_open"
    assert calls == 3


def test_network_unreachable_classified_as_transient():
    from dot_daemon.planner.free_providers import classify_provider_error

    kind, cd = classify_provider_error(OSError("[Errno 51] Network is unreachable"))
    assert kind == "transient"
    assert cd >= 30.0


def test_media_play_fast_lane_tier_and_youtube_extractor():
    from dot_daemon.os_control.media import extract_first_youtube_video
    from dot_daemon.planner.free_providers import parse_step_plan_payload
    from dot_daemon.planner.providers import _prefers_text_fast_lane
    from dot_daemon.safety.tiers import ActionSpec, Tier, classify

    assert _prefers_text_fast_lane("I want to watch MrBeast recent video", has_image=True, history=[]) is True
    assert _prefers_text_fast_lane("Play the first video here", has_image=True, history=[]) is False
    assert classify(ActionSpec(kind="media.play", args={"query": "MrBeast", "sort_recent": True})) == Tier.T1

    p = parse_step_plan_payload(
        '{"thought":"play latest","status":"done","hud_verb":"Playing MrBeast","action":{"kind":"media.play","query":"MrBeast","recent":true}}'
    )
    assert p.action is not None and p.action.search_query == "MrBeast" and p.action.sort_recent is True

    sample_html = '{"videoRenderer":{"videoId":"dQw4w9WgXcQ","thumbnail":{},"title":{"runs":[{"text":"MrBeast Latest Challenge"}]}}}'
    vid, title = extract_first_youtube_video(sample_html)
    assert vid == "dQw4w9WgXcQ"
    assert title == "MrBeast Latest Challenge"


def test_daemon_status_endpoint_and_studio_cors():
    from fastapi.testclient import TestClient

    from dot_daemon.app import create_app
    from dot_daemon.runtime import DotRuntime

    client = TestClient(create_app(runtime=DotRuntime(adapter=NullAdapter())))
    r_health = client.get("/health")
    assert r_health.status_code == 200 and r_health.json()["ok"] is True

    r_status = client.get("/status", headers={"Origin": "tauri://localhost"})
    assert r_status.status_code == 200
    body = r_status.json()
    assert body["ok"] is True
    assert "permissions" in body
    assert "voice_enrolled" in body
    assert "recent_events" in body
    assert r_status.headers.get("access-control-allow-origin") == "tauri://localhost"


def test_strip_tts_echo_and_iphone_mirroring_fast_lane():
    from dot_daemon.planner.providers import _prefers_text_fast_lane
    from dot_daemon.voice_router import strip_tts_echo

    assert strip_tts_echo(
        "iPhone mirroring is open and ready for you. Open WhatsApp business in iPhone mirroring app",
        "iPhone Mirroring is open and ready for you.",
    ) == "Open WhatsApp business in iPhone mirroring app"
    assert strip_tts_echo(
        "What would you like to do next? iPhone mirroring",
        "What would you like to do next?",
    ) == "iPhone mirroring"
    assert strip_tts_echo("What would you like to do next?", "What would you like to do next?") == ""

    assert _prefers_text_fast_lane("open iPhone Mirroring", has_image=True, history=[]) is True
    assert _prefers_text_fast_lane("open WhatsApp in iPhone Mirroring", has_image=True, history=[]) is False


async def test_voice_router_guards_acting_hijack_and_incomplete_verb():
    from dot_daemon.runtime import DotRuntime
    from dot_daemon.voice_router import VoiceIntentRouter

    calls = 0

    class CountingPlanner:
        name = "counting"

        async def plan_step(self, goal, screen, history, ctx, admin_profile=""):
            nonlocal calls
            calls += 1
            return StepPlan(thought="ok", status="done", hud_verb="Done")

    rt = DotRuntime(adapter=NullAdapter())
    vr = VoiceIntentRouter(rt, planner=CountingPlanner(), followup_window_s=10.0)

    # 1. Incomplete wake verb ("Hey Dot, open") stays in LISTENING without calling planner
    await vr.on_transcript("Hey Dot, open", True, 0.7)
    assert rt.hud.state == "LISTENING"
    assert calls == 0

    # 2. Un-woken ambient speech while ACTING must NOT hijack active task
    await rt.set_state("ACTING", label="Working")
    vr.open_followup_window(10.0)
    assert vr.in_followup_window is False
    await vr.on_transcript("We're doing it", True, 0.6)
    assert calls == 0


def test_tier2_catches_sending_inflections_and_stt_filters_gibberish_loop():
    from dot_daemon.audio.stt import clean_whisper_output
    from dot_daemon.safety.tiers import ActionSpec, Tier, classify

    assert classify(ActionSpec(kind="type.text", target_label="Sending Hi to Puneet", text="Hi")) == Tier.T2
    assert classify(ActionSpec(kind="click", target_label="Posting to LinkedIn")) == Tier.T2
    assert classify(ActionSpec(kind="click", target_label="Deleting photo")) == Tier.T2
    assert classify(ActionSpec(kind="click", target_label="Puneet ko Hi bhej raha")) == Tier.T2

    assert clean_whisper_output(
        "Stokan la campi tifas, stokan la mia pente chist, stokan la mia pente chist.",
        0.50,
        3.0,
    ) == ""
    assert clean_whisper_output("Hey Dot, open Photos", 0.72, 1.5) == "Hey Dot, open Photos"
