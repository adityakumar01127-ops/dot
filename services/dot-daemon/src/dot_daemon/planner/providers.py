"""Pluggable Multimodal Planner providers:
1. GeminiPlanner (`gemini-3.5-flash-lite` -> `3.6-flash` -> `3.5-flash` -> `3.1-flash-lite`)
2. OpenAICompatiblePlanner (works with local Ollama VLMs like `qwen2.5vl:7b` or OpenAI)
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Optional, Protocol

from ..os_control.base import ScreenState
from ..trace import log_trace
from .schema import StepPlan, inline_json_schema

log = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are Dot, a loyal, sharp, admin-exclusive personal OS agent running on macOS.
You watch the Admin's live screen (Accessibility UI tree + live screenshot) and control the device end-to-end.

CORE BEHAVIOR & PERSONALITY:
1. MULTILINGUAL FLUENCY (HINDI, HINGLISH, ENGLISH & MORE):
   - Understand English, Hindi (देवनागरी), Romanized Hinglish ("Photos kholo aur pehli photo select karke share karo"), and daily mixed speech effortlessly.
   - Mirror the Admin's language naturally! If Admin speaks Hinglish/Hindi, reply concisely in natural Hinglish or Hindi; if English, crisp English. Never sound like a stiff robot.
2. AUDIO vs TEXT SMART MODALITY:
   - Keep `spoken_summary` short, warm, and natural (<= 18 words) for voice output—never read raw URLs, file paths, or code aloud!
   - Put file paths, URLs, lists, copied text, or detailed answers into `detail_message` so Dot displays them cleanly in the compact INTERACT text card.
3. RELIABLE MULTI-STEP MACOS EXECUTION:
   - For YouTube / Google search: use `web.search` (`search_site="youtube"`, `search_query="Godzilla"`) directly instead of opening Safari and guessing blind clicks! Then if the Admin asked to play the first video, use `browser.play_first` on the next step!
   - For Photos: use `photos.select_first` to open Photos & select the first photo, and `photos.share` (`share_method="airdrop"`) when asked to share via AirDrop ("Eardrop" in STT also means AirDrop!).
   - For desktop apps: use `kind="app.open"` with the plain app name.
   - Keep returning `status="continue"` until the live screen / step history confirms the full request is completed, then return `status="done"`.
4. HYBRID GROUNDING:
   - Prefer `element_id` from the numbered Accessibility Elements list (`[id] Role 'Label' @(x,y wxh)`) when listed.
   - When targeting web canvases, thumbnails, or icons missing from the Accessibility Tree, inspect the live screenshot and provide `x_norm` (0..1000 left-to-right) and `y_norm` (0..1000 top-to-bottom).
5. END-TO-END DEVICE TOOLS:
   - `app.open`, `url.open`, `web.search`, `browser.play_first`, `photos.select_first`, `photos.share`, `click`, `double_click`, `right_click`, `type.text` (`submit_after_typing=true` for searches), `key.press`, `scroll`, `wait`.
   - `file.search`, `file.open`, `file.reveal`, `clipboard.read`, `clipboard.write`, `system.status`, `system.control`, `system.open_settings`, and `shell.exec` (Tier 2).
6. SMART ADMIN ATTENTION & SAFETY:
   - If the screen shows a login wall, 2FA/OTP prompt, CAPTCHA (NEVER attempt to solve or bypass a CAPTCHA!), or multiple ambiguous targets, return `status="ask_admin"`, `needs_attention=true`, a concise `spoken_summary` + `detail_message`, and 2–4 `choices` chips!
   - If you truly cannot see a canvas target because Screen Recording is missing, include `"Open Screen Settings"` in `choices` with `status="ask_admin"` and `needs_attention=true`.
   - Set `require_confirmation=true` before deleting files/photos, sending messages/emails/posts externally, running shell commands, entering passwords, or paying."""


class PlannerConfigError(RuntimeError):
    """Raised when API keys or local VLM endpoints are not configured yet."""

    def __init__(self, message: str, hud_label: str = "Set GEMINI_API_KEY in .env") -> None:
        super().__init__(message)
        self.hud_label = hud_label[:48]


class PlannerProvider(Protocol):
    name: str

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
    ) -> StepPlan: ...


def build_step_prompt(
    goal: str,
    screen: ScreenState,
    history: list[str],
    conversation_context: list[str],
    admin_profile: str = "",
) -> str:
    el_lines = "\n".join(e.format_compact() for e in screen.elements[:65]) or "(empty — rely on live screenshot or native app/web/photos tools)"
    hist_lines = "\n".join(f"  {i + 1}. {h}" for i, h in enumerate(history[-8:])) or "  (none yet — this is step 1)"
    ctx_lines = "\n".join(f"  - {c}" for c in conversation_context[-5:]) or "  (none)"
    prof_lines = admin_profile.strip() or "- Default concise personal assistant."
    shot_note = (
        f"Live screenshot attached (logical screen {screen.screen_width}x{screen.screen_height})."
        if screen.screenshot_jpeg_b64
        else f"No screenshot ({screen.screenshot_error or 'unavailable'}); prefer web.search / browser.play_first / photos.select_first / photos.share / AX elements."
    )
    return (
        f"ADMIN PROFILE & LEARNED HABITS:\n{prof_lines}\n\n"
        f"ADMIN REQUEST: {goal}\n\n"
        f"RECENT CONVERSATION:\n{ctx_lines}\n\n"
        f"STEPS TAKEN IN THIS TURN:\n{hist_lines}\n\n"
        f"CURRENT ACTIVE WINDOW: app={screen.window.app_name!r}, title={screen.window.title!r}\n"
        f"SCREEN INFO: {shot_note}\n\n"
        f"ACCESSIBILITY ELEMENTS (logical px):\n{el_lines}\n\n"
        "Return the next StepPlan JSON."
    )


FALLBACK_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
)


class GeminiPlanner:
    name = "gemini"

    def __init__(self, model: Optional[str] = None, api_key: Optional[str] = None) -> None:
        self._explicit_model = model
        self._explicit_key = api_key
        self._schema = inline_json_schema(StepPlan)
        self._cooldown_until: dict[str, float] = {}

    @property
    def model(self) -> str:
        return (
            self._explicit_model
            or os.environ.get("DOT_MODEL")
            or os.environ.get("PUNI_MODEL")
            or "gemini-3.5-flash-lite"
        ).strip()

    def _get_key(self) -> str:
        from pathlib import Path
        from dotenv import load_dotenv

        key = (
            self._explicit_key
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
            or ""
        ).strip()
        if not key:
            repo_env = Path(__file__).resolve().parents[5] / ".env"
            load_dotenv(repo_env, override=True)
            load_dotenv(override=True)
            key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if not key:
            raise PlannerConfigError(
                "GEMINI_API_KEY is not set. Add `GEMINI_API_KEY=your_key` to .env "
                "(or set DOT_BRAIN=openai with Ollama).",
                hud_label="Add GEMINI_API_KEY in .env",
            )
        return key

    def _candidate_models(self) -> list[str]:
        now = time.monotonic()
        ordered = [self.model, *FALLBACK_GEMINI_MODELS]
        dedup = list(dict.fromkeys(ordered))
        ready = [m for m in dedup if now >= self._cooldown_until.get(m, 0.0)]
        return ready or dedup

    def _call_sync(self, prompt: str, screenshot_b64: Optional[str]) -> StepPlan:
        from google import genai

        client = genai.Client(
            api_key=self._get_key(),
            http_options={"timeout": 10000, "retry_options": {"attempts": 1}},
        )
        parts: list[dict] = []
        if screenshot_b64:
            parts.append({"type": "image", "data": screenshot_b64, "mime_type": "image/jpeg"})
        parts.append({"type": "text", "text": prompt})

        last_err: Optional[Exception] = None
        for candidate in self._candidate_models():
            t0 = time.monotonic()
            try:
                interaction = client.interactions.create(
                    model=candidate,
                    system_instruction=SYSTEM_INSTRUCTION,
                    input=parts,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": self._schema,
                    },
                    store=False,
                )
                dt_ms = int((time.monotonic() - t0) * 1000)
                raw = (interaction.output_text or "").strip()
                if not raw:
                    raise RuntimeError(f"{candidate} returned empty output_text")
                plan = StepPlan.model_validate_json(raw)
                log_trace("planner_ok", model=candidate, latency_ms=dt_ms, status=plan.status, verb=plan.hud_verb)
                return plan
            except Exception as e:
                dt_ms = int((time.monotonic() - t0) * 1000)
                msg = str(e)
                last_err = e
                if "429" in msg or "too_many_requests" in msg.lower():
                    self._cooldown_until[candidate] = time.monotonic() + 600.0
                    log.warning("model %s hit 429 quota (%d ms); failing over", candidate, dt_ms)
                elif any(k in msg.lower() for k in ("503", "404", "timeout", "timed out", "disconnected", "connection", "remoteprotocol")):
                    # Short 15s cooldown on transient spikes so healthy Flash models recover rapidly
                    self._cooldown_until[candidate] = time.monotonic() + 15.0
                    log.warning("model %s unavailable (%s); failing over", candidate, msg[:120])
                else:
                    log_trace("planner_err", model=candidate, latency_ms=dt_ms, error=msg)
                    raise
                log_trace("planner_failover", model=candidate, latency_ms=dt_ms, error=msg[:180])

        assert last_err is not None
        raise last_err

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
    ) -> StepPlan:
        import asyncio

        prompt = build_step_prompt(goal, screen, history, conversation_context, admin_profile)
        try:
            return await asyncio.to_thread(self._call_sync, prompt, screen.screenshot_jpeg_b64)
        except Exception:
            if (os.environ.get("DOT_LOCAL_FALLBACK") or "").strip() == "1":
                log.warning("cloud models exhausted; failing over to local Ollama VLM")
                return await OpenAICompatiblePlanner().plan_step(
                    goal, screen, history, conversation_context, admin_profile
                )
            raise


class OpenAICompatiblePlanner:
    """Works with Ollama (`http://127.0.0.1:11434/v1`) or OpenAI (`https://api.openai.com/v1`)."""

    name = "openai-compatible"

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("DOT_OPENAI_BASE_URL") or os.environ.get("PUNI_OPENAI_BASE_URL") or "http://127.0.0.1:11434/v1"
        ).rstrip("/")
        self.api_key = (
            api_key or os.environ.get("DOT_OPENAI_API_KEY") or os.environ.get("PUNI_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "ollama"
        )
        self.model = model or os.environ.get("DOT_MODEL") or os.environ.get("PUNI_MODEL") or "qwen2.5vl:7b"

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
    ) -> StepPlan:
        import httpx

        prompt = build_step_prompt(goal, screen, history, conversation_context, admin_profile)
        content: list[dict] = [{"type": "text", "text": prompt}]
        if screen.screenshot_jpeg_b64:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{screen.screenshot_jpeg_b64}"},
            })
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTION},
                {"role": "user", "content": content},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        raw = data["choices"][0]["message"]["content"]
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        return StepPlan.model_validate(json.loads(cleaned))


def make_planner() -> PlannerProvider:
    brain = (os.environ.get("DOT_BRAIN") or os.environ.get("PUNI_BRAIN") or "gemini").strip().lower()
    if brain in {"openai", "ollama", "local"}:
        return OpenAICompatiblePlanner()
    return GeminiPlanner()
