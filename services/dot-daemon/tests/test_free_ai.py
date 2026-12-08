"""Unit tests for the 4-tier Free AI Cascade, local auto-discovery, and offline skill brain."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx

from dot_daemon.app import create_app
from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.null import NullAdapter
from dot_daemon.planner.agent import AgentLoop
from dot_daemon.planner.free_providers import (
    classify_provider_error,
    collect_gemini_keys,
    configured_free_cloud_endpoints,
    discover_local_endpoints,
    parse_step_plan_payload,
)
from dot_daemon.planner.local_brain import match_ax_element, plan_locally
from dot_daemon.planner.providers import (
    FALLBACK_GEMINI_MODELS,
    FreeCascadePlanner,
    GeminiPlanner,
)
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.voice_router import VoiceIntentRouter


def test_gemma4_free_pool_and_error_classification(monkeypatch):
    assert FALLBACK_GEMINI_MODELS[0] == "gemini-3.1-flash-lite"
    assert "gemma-4-26b-a4b-it" in FALLBACK_GEMINI_MODELS[:3]
    assert classify_provider_error(RuntimeError("504 DEADLINE_EXCEEDED"))[0] == "transient"
    assert classify_provider_error(RuntimeError("RESOURCE_EXHAUSTED 429"))[0] == "quota"
    assert classify_provider_error(RuntimeError("401 Invalid API Key"))[0] == "auth"

    monkeypatch.setenv("GEMINI_API_KEYS", "k_one, k_two")
    monkeypatch.setenv("GEMINI_API_KEY", "k_three")
    assert collect_gemini_keys() == ["k_one", "k_two", "k_three"]


def test_configured_free_cloud_providers_discovery(monkeypatch):
    for var in (
        "GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "GITHUB_TOKEN", "GITHUB_MODELS_KEY",
        "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "DOT_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or_test")

    eps = configured_free_cloud_endpoints()
    pids = [e.provider_id for e in eps]
    assert "groq" in pids
    assert "openrouter" in pids
    assert any(e.provider_id == "groq" and "qwen3.8" in e.model for e in eps)
    assert any(e.provider_id == "openrouter" and (":free" in e.model or e.model == "openrouter/free") and e.supports_vision for e in eps)


async def test_local_server_auto_discovery_ranks_vision_models(monkeypatch):
    class MockResponse:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class MockClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str):
            if url.endswith("/api/tags"):
                return MockResponse(200, {"models": [{"name": "llama3.2:3b"}, {"name": "qwen2.5vl:7b"}]})
            raise httpx.ConnectError("closed")

    monkeypatch.setattr(httpx, "AsyncClient", MockClient)
    eps = await discover_local_endpoints(force_refresh=True)
    assert len(eps) == 2
    assert eps[0].provider_id == "ollama"
    assert eps[0].model == "qwen2.5vl:7b"
    assert eps[0].supports_vision is True


def test_offline_local_skill_brain_and_fuzzy_ax_match():
    els = [
        UIElement(id=1, role="AXButton", label="Profiles", x=100, y=50, width=80, height=30),
        UIElement(id=2, role="AXButton", label="Aditya", x=400, y=550, width=90, height=90),
    ]
    screen = ScreenState(window=WindowInfo("Safari", 123, "Netflix"), screen_width=1440, screen_height=900, elements=els)

    assert match_ax_element("ADT", els).id == 2  # Consonant STT approximation!
    p_click = plan_locally("Open ADT section", screen, [])
    assert p_click is not None and p_click.action is not None
    assert p_click.action.kind == "click" and p_click.action.element_id == 2

    p_yt = plan_locally("open youtube and search doomsday", screen, [])
    assert p_yt is not None and p_yt.action is not None
    assert p_yt.action.kind == "web.search" and p_yt.action.search_query == "doomsday"

    p_done = plan_locally("open youtube and search doomsday", screen, ["Searching YouTube [web.search] -> ok"])
    assert p_done is not None and p_done.status == "done"


async def test_cascade_fails_over_from_gemini_429_to_free_cloud_then_offline(monkeypatch):
    for var in (
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "GITHUB_TOKEN", "GITHUB_MODELS_KEY",
        "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "DOT_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DOT_LOCAL_FALLBACK", "0")
    monkeypatch.setenv("GEMINI_API_KEY", "fake_gem")
    monkeypatch.setenv("GROQ_API_KEY", "fake_groq")

    class FailingGemini(GeminiPlanner):
        def _call_sync(self, prompt, screenshot_b64, abort_event=None):
            raise RuntimeError("429 Rate limit exceeded")

    seen_calls: list[str] = []

    async def fake_post(self, url, headers=None, json=None):
        seen_calls.append(json["model"])
        plan = StepPlan(
            thought="via groq free",
            status="continue",
            hud_verb="Opening YouTube",
            action=PlannedAction(kind="web.search", search_site="youtube", search_query="music"),
        )
        return SimpleNamespace(
            status_code=200,
            text="",
            json=lambda: {"choices": [{"message": {"content": plan.model_dump_json()}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    cascade = FreeCascadePlanner(gemini=FailingGemini(api_key="fake_gem"))
    screen = NullAdapter().observe_screen()
    res = await cascade.plan_step("Open YouTube and search music", screen, [], [])
    assert res.action is not None and res.action.kind == "web.search"
    assert cascade.last_provider_used.startswith("groq:")
    assert seen_calls

    # Now make Groq fail too -> offline LocalRulePlanner handles the step seamlessly!
    async def failing_post(self, url, headers=None, json=None):
        return SimpleNamespace(status_code=429, text="rate limit", json=lambda: {})

    monkeypatch.setattr(httpx.AsyncClient, "post", failing_post)
    res2 = await cascade.plan_step("Open YouTube and search doomsday", screen, [], [])
    assert res2.action is not None and res2.action.search_query == "doomsday"
    assert cascade.last_provider_used == "local-skill"


async def test_cascade_surfaces_setup_card_only_for_unconfigured_open_ended_goal(monkeypatch):
    for var in (
        "GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY",
        "GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "GITHUB_TOKEN", "GITHUB_MODELS_KEY",
        "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "DOT_OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DOT_LOCAL_FALLBACK", "0")

    rt = DotRuntime(adapter=NullAdapter())
    loop = AgentLoop(rt, FreeCascadePlanner())
    outcome = await loop.run_goal("Summarize this complex research paper in 5 bullet points")
    assert outcome == "interact_open"
    assert rt.hud.state == "INTERACT"
    assert "GROQ_API_KEY" in (rt.hud.snapshot.message or "")


async def test_voice_stop_listening_bye_and_nav_shortcuts_use_zero_api_calls():
    class FailIfCalledPlanner:
        name = "fail-if-called"

        async def plan_step(self, *args, **kwargs):
            raise AssertionError("LLM planner should not be called")

    adapter = NullAdapter()
    rt = DotRuntime(adapter=adapter)
    vr = VoiceIntentRouter(rt, planner=FailIfCalledPlanner(), followup_window_s=5.0)
    vr.open_followup_window(5.0)

    await vr.on_transcript("Scroll down", True, 0.95)
    await vr.on_transcript("New tab", True, 0.95)
    await vr.on_transcript("Next track", True, 0.95)
    await asyncio.sleep(0.05)
    assert [a.kind for a in adapter.performed] == ["scroll", "key.press", "system.control"]

    await vr.on_transcript("Stop listening right now.", True, 0.92)
    assert rt.hud.state == "DORMANT"
    assert not vr.in_followup_window


def test_parse_step_plan_payload_handles_fences_and_providers_endpoint(monkeypatch):
    raw = '<think>planning step</think>\nHere is the plan:\n```json\n{"thought":"ok","status":"done","hud_verb":"Done"}\n```'
    parsed = parse_step_plan_payload(raw)
    assert parsed.status == "done"

    monkeypatch.setenv("DOT_LOCAL_FALLBACK", "0")
    client = TestClient(create_app(DotRuntime(adapter=NullAdapter())))
    resp = client.get("/providers")
    assert resp.status_code == 200
    body = resp.json()
    assert body["offline_skill_engine"] is True
    assert "free_cloud" in body and "gemini" in body
