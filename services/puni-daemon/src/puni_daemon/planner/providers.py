"""Pluggable Multimodal Planner providers:
1. GeminiPlanner (`gemini-4-hydrogen` via `google-genai` Interactions API, `store=False`)
2. OpenAICompatiblePlanner (works with local Ollama VLMs like `qwen2.5vl:7b` or OpenAI)
"""
from __future__ import annotations

import json
import logging
import os
from typing import Optional, Protocol

from ..os_control.base import ScreenState
from .schema import StepPlan, inline_json_schema

log = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are Puni, a fast, precise autonomous desktop OS agent running on macOS.
You watch the user's live screen (Accessibility UI tree + live screenshot) and execute multi-step GUI tasks end-to-end.

RULES:
1. MULTI-STEP COMPLETION: Never stop after just opening an app if the user asked to do something inside it (e.g., "open YouTube and search Godzilla", "open Photos and select a photo", "share it"). Keep returning status="continue" step-by-step until the live screen proves the full request is completed, then return status="done".
2. HYBRID GROUNDING:
   - First check the numbered Accessibility Elements list (`[id] Role 'Label' @(x,y wxh)`). If the exact button, search field, photo cell, or menu item is listed, set `element_id` to its integer ID.
   - If the target is inside a web canvas, video card, photo thumbnail grid, or icon not listed in the Accessibility Tree, inspect the live screenshot and provide `x_norm` (0..1000 left-to-right) and `y_norm` (0..1000 top-to-bottom) pointing at the visual center of the target!
3. APP LAUNCHING:
   - Always use `kind="app.open"` with the plain app name (e.g. `app="YouTube"`, `app="Photos"`, `app="Spotify"`, `app="Safari"`). The OS adapter automatically prefers installed desktop/PWA apps before falling back to browser shortcuts.
   - Only use `url.open` if the user explicitly asks for a URL or website when no desktop app applies.
4. TYPING & SEARCHING:
   - To type into a search bar or text box, use `kind="type.text"` with `element_id` (or `x_norm`/`y_norm` of the input box) so Puni clicks to focus it first, set `text` to the query, and set `submit_after_typing=true` when submitting a search!
   - Shortcut tip: On YouTube or many web apps, `/` focuses search, or clicking the visual search input at top-center works reliably.
5. SAFETY:
   - Set `require_confirmation=true` before deleting files/photos, sending messages/emails/posts externally, entering passwords, or completing purchases. Opening a Share menu or selecting a photo does NOT need confirmation—only final external transmission or deletion does.
6. OUTPUT: Return valid JSON matching the StepPlan schema."""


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
    ) -> StepPlan: ...


def build_step_prompt(
    goal: str,
    screen: ScreenState,
    history: list[str],
    conversation_context: list[str],
) -> str:
    el_lines = "\n".join(e.format_compact() for e in screen.elements[:65]) or "(empty — rely on live screenshot x_norm/y_norm)"
    hist_lines = "\n".join(f"  {i + 1}. {h}" for i, h in enumerate(history[-8:])) or "  (none yet — this is step 1)"
    ctx_lines = "\n".join(f"  - {c}" for c in conversation_context[-4:]) or "  (none)"
    shot_note = (
        f"Live screenshot attached (logical screen {screen.screen_width}x{screen.screen_height})."
        if screen.screenshot_jpeg_b64
        else f"No screenshot ({screen.screenshot_error or 'unavailable'}); use Accessibility Elements or keyboard shortcuts."
    )
    return (
        f"USER GOAL: {goal}\n\n"
        f"RECENT CONVERSATION:\n{ctx_lines}\n\n"
        f"STEPS TAKEN SO FAR:\n{hist_lines}\n\n"
        f"CURRENT ACTIVE WINDOW: app={screen.window.app_name!r}, title={screen.window.title!r}\n"
        f"SCREEN INFO: {shot_note}\n\n"
        f"ACCESSIBILITY ELEMENTS (logical px):\n{el_lines}\n\n"
        "Decide the single best next StepPlan JSON."
    )


class GeminiPlanner:
    name = "gemini"

    def __init__(self, model: Optional[str] = None, api_key: Optional[str] = None) -> None:
        self.model = model or os.environ.get("PUNI_MODEL") or "gemini-4-hydrogen"
        self._explicit_key = api_key
        self._schema = inline_json_schema(StepPlan)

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
                "GEMINI_API_KEY is not set. Add `GEMINI_API_KEY=your_key` to /Users/adityakumar/puni/.env "
                "(or set PUNI_BRAIN=openai with Ollama).",
                hud_label="Add GEMINI_API_KEY in .env",
            )
        return key

    def _call_sync(self, prompt: str, screenshot_b64: Optional[str]) -> StepPlan:
        from google import genai

        client = genai.Client(api_key=self._get_key())
        parts: list[dict] = []
        if screenshot_b64:
            parts.append({"type": "image", "data": screenshot_b64, "mime_type": "image/jpeg"})
        parts.append({"type": "text", "text": prompt})

        interaction = client.interactions.create(
            model=self.model,
            system_instruction=SYSTEM_INSTRUCTION,
            input=parts,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": self._schema,
            },
            store=False,
        )
        raw = (interaction.output_text or "").strip()
        if not raw:
            raise RuntimeError("Gemini returned empty output_text")
        return StepPlan.model_validate_json(raw)

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
    ) -> StepPlan:
        import asyncio

        prompt = build_step_prompt(goal, screen, history, conversation_context)
        return await asyncio.to_thread(self._call_sync, prompt, screen.screenshot_jpeg_b64)


class OpenAICompatiblePlanner:
    """Works with Ollama (`http://127.0.0.1:11434/v1`) or OpenAI (`https://api.openai.com/v1`)."""

    name = "openai-compatible"

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("PUNI_OPENAI_BASE_URL") or "http://127.0.0.1:11434/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("PUNI_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "ollama"
        self.model = model or os.environ.get("PUNI_MODEL") or "qwen2.5vl:7b"

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
    ) -> StepPlan:
        import httpx

        prompt = build_step_prompt(goal, screen, history, conversation_context)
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
        # Strip markdown fences if a local model wraps JSON
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        return StepPlan.model_validate(json.loads(cleaned))


def make_planner() -> PlannerProvider:
    brain = (os.environ.get("PUNI_BRAIN") or "gemini").strip().lower()
    if brain in {"openai", "ollama", "local"}:
        return OpenAICompatiblePlanner()
    return GeminiPlanner()
