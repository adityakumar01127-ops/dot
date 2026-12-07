"""End-to-end tests for Dot's Cognitive Brain & 5 Tentacles (`v0.5.0`)."""
from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
from PIL import Image

from dot_daemon.app import create_app
from dot_daemon.brain import BrainCortex, ReflectionEngine, StepRecord
from dot_daemon.os_control.base import ScreenState, UIElement, WindowInfo
from dot_daemon.os_control.browser_bridge import parse_domain_from_url
from dot_daemon.planner.agent import AgentLoop
from dot_daemon.planner.providers import build_step_prompt
from dot_daemon.planner.schema import PlannedAction, StepPlan
from dot_daemon.runtime import DotRuntime
from dot_daemon.safety.tiers import ActionSpec
from dot_daemon.security.playbooks import PlaybookStore
from dot_daemon.security.vault import AdminVault


def _vault(tmp_path: Path) -> AdminVault:
    key = AESGCM.generate_key(bit_length=256)
    return AdminVault(vault_dir=tmp_path, key_provider=lambda _d: key)


def _solid_jpeg_b64(rgb: tuple[int, int, int] = (24, 26, 30)) -> str:
    img = Image.new("RGB", (160, 100), rgb)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_pain_to_skill_reflection_and_scoped_recall(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    reflector = ReflectionEngine(cortex)

    # Simulate Dec 7 Opera + claude.ai trace: bare click -> NO_SCREEN_CHANGE, browser.dom_type -> worked!
    res = reflector.reflect_episode(
        goal="chat with Claude AI in Opera and introduce yourself",
        outcome="done",
        duration_ms=4200,
        steps=[
            StepRecord(1, "Opera", "claude.ai", "app.open", "Opera", "ok", changed=None),
            StepRecord(2, "Opera", "claude.ai", "click", "Reply input", "ok", changed=False),
            StepRecord(3, "Opera", "claude.ai", "browser.dom_type", "Reply input", "ok", changed=True),
        ],
    )
    assert res["lessons_added"] >= 2

    # Tentacle 1: Scoped recall on claude.ai retrieves DO + AVOID lessons + PROVEN STRATEGY
    wisdom = cortex.recall("send hello to Claude", app_name="Opera", domain="claude.ai")
    assert len(wisdom.lessons) >= 2
    polarities = {x.polarity for x in wisdom.lessons}
    assert "do" in polarities and "avoid" in polarities
    assert wisdom.strategy_hint != ""

    prompt = build_step_prompt(
        "send hello to Claude",
        ScreenState(window=WindowInfo("Opera", 1, "Claude", domain="claude.ai"), screen_width=1440, screen_height=900),
        history=[],
        conversation_context=[],
        brain_text=wisdom.format_for_prompt(),
    )
    assert "LEARNED BRAIN MEMORY" in prompt
    assert "browser.dom_type" in prompt
    assert "domain='claude.ai'" in prompt

    # Unrelated desktop app ('Notes') must NOT be polluted by claude.ai rules
    notes_wisdom = cortex.recall("write grocery list", app_name="Notes", domain=None)
    assert all(x.scope_key != "claude.ai" for x in notes_wisdom.lessons)


def test_confidence_reinforcement_decay_and_admin_corrections(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    reflector = ReflectionEngine(cortex)

    lid = cortex.upsert_lesson(
        scope_type="domain",
        scope_key="irctc.co.in",
        polarity="do",
        action_kind="browser.select_autocomplete",
        target_hint="To station",
        rule="Always use browser.select_autocomplete for station dropdowns.",
        initial_confidence=0.70,
    )
    cortex.reinforce_lessons([lid], delta=0.10)
    w1 = cortex.recall("book train", app_name="Safari", domain="irctc.co.in")
    assert w1.lessons[0].confidence >= 0.80

    # Decay repeatedly -> self-cleans once confidence drops below 0.25
    for _ in range(4):
        cortex.decay_lessons([lid], penalty=0.18)
    w2 = cortex.recall("book train", app_name="Safari", domain="irctc.co.in")
    assert len(w2.lessons) == 0

    # Admin correction extraction
    reflector.reflect_episode(
        goal="open browser | Admin details: use Opera instead of Safari, already open in Opera",
        outcome="done",
        duration_ms=1100,
        steps=[StepRecord(1, "Opera", "claude.ai", "browser.switch_tab", "Claude", "ok")],
    )
    summary = cortex.summary_public()
    assert summary["lesson_count"] >= 2
    assert any("Opera" in x["rule"] for x in summary["lessons"])


def test_real_time_pain_avoidance_reflex_in_agent_loop(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")
    cortex.upsert_lesson(
        scope_type="domain",
        scope_key="claude.ai",
        polarity="avoid",
        action_kind="click",
        target_hint="Reply",
        rule="Avoid bare click on Reply input; use browser.dom_type directly.",
        initial_confidence=0.82,
    )
    cortex.upsert_lesson(
        scope_type="domain",
        scope_key="claude.ai",
        polarity="do",
        action_kind="browser.dom_type",
        target_hint="Reply",
        rule="Use browser.dom_type with element_id to focus and type into Reply input.",
        initial_confidence=0.86,
    )

    static_b64 = _solid_jpeg_b64()
    seen_histories: list[list[str]] = []

    class FakeReflexPlanner:
        name = "fake"

        async def plan_step(self, goal: str, screen: ScreenState, history: list[str], conversation_context: list[str], **_kw) -> StepPlan:
            seen_histories.append(list(history))
            if len(seen_histories) == 1:
                return StepPlan(
                    thought="Try clicking input",
                    status="continue",
                    hud_verb="Clicking input",
                    action=PlannedAction(kind="click", element_id=1, target_label="Reply"),
                )
            return StepPlan(
                thought="Reflex triggered — switched to dom_type and finished",
                status="done",
                hud_verb="Sent hello",
                spoken_summary="Sent hello to Claude.",
            )

    rt = DotRuntime()

    def fake_observe(_include_shot: bool = True) -> ScreenState:
        return ScreenState(
            window=WindowInfo("Opera", 1, "Claude", domain="claude.ai"),
            screen_width=1440,
            screen_height=900,
            elements=[UIElement(1, "DOMInput", "Reply", 600, 820, 400, 44, source="dom", dom_id=1)],
            screenshot_jpeg_b64=static_b64,
            raw_screenshot_jpeg_b64=static_b64,
        )

    rt.router.adapter.observe_screen = fake_observe  # type: ignore[method-assign]
    rt.router.adapter.perform = lambda spec: "click @(600,820)"  # type: ignore[method-assign]

    loop = AgentLoop(rt, FakeReflexPlanner(), brain=cortex, step_settle_s=0.0, done_hold_s=0.0)
    out = asyncio.run(loop.run_goal("Say hello to Claude", input_source="typed"))
    assert out in {"done", "interact_open"}
    assert any("BRAIN REFLEX (KNOWN TRAP on claude.ai)" in h for h in seen_histories[1])


def test_domain_parser_and_entity_safe_fuzzy_playbooks(tmp_path: Path) -> None:
    assert parse_domain_from_url("https://www.claude.ai/chat/abc?secret=123") == "claude.ai"
    assert parse_domain_from_url("https://www.irctc.co.in/nget/train-search") == "irctc.co.in"
    assert parse_domain_from_url("not-a-url") is None

    pb_store = PlaybookStore(_vault(tmp_path))
    pb_store.record_verified_run(
        "Open Safari and go to YouTube",
        [
            ActionSpec(kind="app.open", args={"app": "Safari"}),
            ActionSpec(kind="url.open", args={"url": "https://www.youtube.com"}),
        ],
    )
    # Paraphrase with same target entities matches!
    assert pb_store.match("Hey Dot launch Safari then open YouTube") is not None
    # Different app entity MUST NOT falsely match!
    assert pb_store.match("Open Opera and go to YouTube") is None


def test_provider_synapse_bandit_surge_breaker_and_brain_endpoints(tmp_path: Path) -> None:
    cortex = BrainCortex(db_path=tmp_path / "brain.db")

    # 2 consecutive 503 surge failures across distinct Gemini models open the 45s surge breaker
    assert not cortex.is_provider_surge_open("gemini")
    cortex.record_synapse_result(provider="gemini", model="gemini-3.5-flash-lite", ok=False, latency_ms=3200, is_surge_error=True)
    assert not cortex.is_provider_surge_open("gemini")
    cortex.record_synapse_result(provider="gemini", model="gemini-3.1-flash-lite", ok=False, latency_ms=1100, is_surge_error=True)
    assert cortex.is_provider_surge_open("gemini")

    # Fast healthy fallback scores strictly higher than failing provider
    cortex.record_synapse_result(provider="openrouter", model="nvidia/nemotron-3.5-super-vl:free", ok=True, latency_ms=1400)
    assert cortex.synapse_score("openrouter", "nvidia/nemotron-3.5-super-vl:free") > cortex.synapse_score("gemini", "gemini-3.5-flash-lite")

    # One healthy recovery clears surge breaker immediately
    cortex.record_synapse_result(provider="gemini", model="gemini-3.1-flash-lite", ok=True, latency_ms=1500)
    assert not cortex.is_provider_surge_open("gemini")

    # Verify REST API endpoints (/brain/summary, DELETE /brain/lessons/{id}, POST /brain/clear)
    lid = cortex.upsert_lesson(
        scope_type="app",
        scope_key="safari",
        polarity="do",
        rule="Dismiss cookie banner first.",
        initial_confidence=0.80,
    )
    rt = DotRuntime()
    rt._vault = _vault(tmp_path)  # type: ignore[attr-defined]
    rt._brain = cortex  # type: ignore[attr-defined]
    app = create_app(runtime=rt)

    with TestClient(app) as client:
        r_sum = client.get("/brain/summary")
        assert r_sum.status_code == 200
        assert r_sum.json()["lesson_count"] == 1
        assert len(r_sum.json()["synapses"]) >= 2

        r_del = client.delete(f"/brain/lessons/{lid}")
        assert r_del.status_code == 200
        assert r_del.json()["lesson_count"] == 0

        r_clr = client.post("/brain/clear")
        assert r_clr.status_code == 200
        assert r_clr.json()["episode_count"] == 0
