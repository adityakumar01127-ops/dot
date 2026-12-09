"""Pluggable Multimodal Planner Cascade with Free AI Tools & Local Auto-Discovery.

Execution Tiers (automatically fails over across all healthy free brains):
1. Google Gemini + Gemma 4 Free-Tier Pool (`GEMINI_API_KEYS` / `GEMINI_API_KEY`)
2. Free Cloud OpenAI-Compatible APIs (`GROQ_API_KEY`, `CEREBRAS_API_KEY`,
   `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `GITHUB_TOKEN`, `NVIDIA_API_KEY`, `HF_TOKEN`)
3. Auto-Discovered Local AI Servers (`Ollama`, `LM Studio`, `Jan`, `llama.cpp`)
4. Zero-API Deterministic OS & AX-Tree Fallback (`local_brain.plan_locally`)
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from typing import Any, Optional, Protocol
import weakref

from ..brain import BrainCortex, get_global_brain
from ..os_control.base import ScreenState
from ..os_control.web_atlas import format_atlas_hint
from ..trace import log_trace
from .free_providers import (
    _SCHEMA_GUIDE,
    DiscoveredEndpoint,
    build_openai_messages,
    classify_provider_error,
    collect_gemini_keys,
    configured_free_cloud_endpoints,
    discover_local_endpoints,
    free_setup_instructions,
    parse_step_plan_payload,
)
from .local_brain import plan_locally
from .schema import StepPlan, inline_json_schema

log = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """You are Dot, a loyal, fast, admin-exclusive personal OS agent on macOS. You watch the live screen (AX + [dom] + [som_visual] + Set-of-Marks screenshot) and act end-to-end.

1. VOICE & TONE: Sound like a warm, sharp human teammate in English, Hinglish, or Hindi. Never use bot phrasing ("I have successfully...", "Certainly!", "As requested"). Keep `spoken_summary` <= 16 words with zero raw URLs, file paths, or markdown; put details/paths/lists in `detail_message`.
2. PREFER 1-STEP TOOLS OVER UI CLICKING:
   - Play/watch media: `media.play` (`search_query`, `sort_recent=true` for recent/latest/new/naya) in 1 step (`status="done"`). YouTube/Google search: `web.search`.
   - Docs/Data/Research: `presentation.create`, `document.create_docx`, `spreadsheet.create_xlsx`, `pdf.extract_text`, `web.deep_research`, `web.extract_page`.
   - Email, Watchdogs & Vault: `mail.triage` (headless Apple Mail / open Gmail inbox summary + batch reply drafts; ALWAYS execute `mail.triage` fresh — NEVER answer email checks from `RECENT CONVERSATION`!), `watchdog.create` / `watchdog.list` / `watchdog.delete` (recurring ConfirmTkt/price checks in daemon loop), `vault.autofill` (fill college/job/passport/tax portal forms from `~/.dot/vault.enc`) & `vault.save_fact` (`fact_key`, `text`).
   - macOS native: `calendar.create_event`, `reminder.create`, `notes.create`, `contacts.search`, `shortcuts.run` (T2).
   - Social: `content.research_draft` -> `social.compose` -> Post (`require_confirmation=true`); if ChatGPT explicitly requested, open/type/`wait`/copy/paste/Post (`require_confirmation=true`).
   - Apps & Files: `app.open` (desktop app), `app.quit` (NEVER blind `cmd+q`), `url.open` (default browser), `file.search`/`file.read` (NEVER `shell.exec find/cat`), `file.write` + `file.open` (HTML/CSV/code).
3. BROWSERS & BOOKINGS (5-STAGE):
   - Switch open tabs via `browser.switch_tab` (`tab_query`); work in whichever browser already holds the target site.
   - Stage 1: Clear modals/language popups BEFORE clicking background fields. If `504`/`502`/`Unable to perform transaction` appears, pause with `status="ask_admin"`, `choices=["Retry Page", "Open ConfirmTkt", "Open Ixigo", "Cancel"]` (`https://www.confirmtkt.com/rbooking-d/` or `https://www.ixigo.com/trains`).
   - Stage 2: On station/airport/city autocomplete boxes (including click-to-open text boxes like ConfirmTkt 'From'/'To'), ALWAYS use `browser.select_autocomplete` (`text`, `select_option`) or click the visible 'From'/'To' label first — NEVER raw `type.text` with `submit_after_typing=true`, and NEVER ask Admin for coordinates, element IDs, or field locations!
   - Stage 3: Reuse `RECENT CONVERSATION` slots (fix mild STT homophones); ask only missing route/date/size.
   - Stage 4: For tickets/food/clothes/cabs, compare top options (Price/Time/Rating) first & offer Top 3 `choices` chips (`status="ask_admin"`), OR once chosen batch up to 4 steps via `actions` to fill cart/checkout quickly. On Login/OTP/CAPTCHA, NEVER solve/bypass — pause with `choices=["Continue Booking", "Cancel"]`.
   - Stage 5: Set `require_confirmation=true` before final payment/place order/request ride/send/post/delete/shell/password — NEVER charge money automatically!
   - Research queries: prefer `web.deep_research` (`search_query`) for parallel GitHub/HN/ArXiv/news/price comparison, then present crisp comparison tables in `detail_message`. Use `web.search` with `search_site` (`amazon`, `flipkart`, `swiggy`, `zomato`, `myntra`, `confirmtkt`, `google_flights`, `bookmyshow`, `youtube`, `google`) to jump straight to site results in 1 step!
4. SPECIAL APPS & VERIFICATION:
   - Inside `iPhone Mirroring`, NEVER press `cmd+h`; use `cmd+1` Home, `cmd+2` Switcher, `cmd+3` Spotlight -> `type.text`.
   - On WhatsApp/chat: focus bottom composer (`x_norm`/`y_norm`, `submit_after_typing=false` on iPhone), verify typed text on live screenshot, click Send (`require_confirmation=true`). NEVER claim `done` unless sent bubble/change is visible!
   - `[dom]` controls use `browser.dom_click`/`browser.dom_type` (~100ms). History coords are normalized `0..1000`. Never return `done` after `NO_SCREEN_CHANGE`.
5. METACOGNITION: When `status == "continue"`, set `expected_outcome`. On step 2+, fill `self_check` honestly; pivot immediately on `REALITY_MISMATCH` or `STRATEGY PIVOT`."""


class PlannerConfigError(RuntimeError):
    """Raised when no AI provider or local skill can handle the goal."""

    def __init__(self, message: str, hud_label: str = "Free AI Setup") -> None:
        super().__init__(message)
        self.hud_label = hud_label[:48]


class AllProvidersExhaustedError(RuntimeError):
    """Raised when every configured cloud/local AI backend is rate-limited or unreachable."""


class PlannerProvider(Protocol):
    name: str

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
        blackboard_text: str = "",
        brain_text: str = "",
        strategy_text: str = "",
    ) -> StepPlan: ...


def build_step_prompt(
    goal: str,
    screen: ScreenState,
    history: list[str],
    conversation_context: list[str],
    admin_profile: str = "",
    milestones_text: str = "",
    blackboard_text: str = "",
    brain_text: str = "",
    strategy_text: str = "",
) -> str:
    el_lines = "\n".join(e.format_compact() for e in screen.elements[:45]) or "(empty — rely on live screenshot or native app/file/web tools)"
    hist_lines = "\n".join(f"  {i + 1}. {h}" for i, h in enumerate(history[-6:])) or "  (none yet — this is step 1)"
    ctx_lines = "\n".join(f"  - {c}" for c in conversation_context[-4:]) or "  (none)"
    prof_lines = admin_profile.strip() or "- Default concise personal assistant."
    strat_trimmed = strategy_text.strip()[:520]
    strategy_block = f"PRE-FLIGHT STRATEGY CONTRACT (SELF-QUESTIONED PLAN):\n{strat_trimmed}\n\n" if strat_trimmed else ""
    milestone_block = f"MILESTONE CHECKLIST:\n{milestones_text}\n\n" if milestones_text.strip() else ""
    bb_trimmed = blackboard_text.strip()[:900]
    bb_block = f"SHARED BLACKBOARD WORKING MEMORY:\n{bb_trimmed}\n\n" if bb_trimmed else ""
    br_trimmed = brain_text.strip()[:540]
    brain_block = f"LEARNED BRAIN MEMORY (PAST EXPERIENCE ON THIS APP/SITE):\n{br_trimmed}\n\n" if br_trimmed else ""
    atlas_txt = format_atlas_hint(goal, screen.window.domain, max_chars=480)
    atlas_block = f"{atlas_txt}\n\n" if atlas_txt else ""
    dom_note = f", domain={screen.window.domain!r}" if screen.window.domain else ""
    shot_note = (
        f"Live Set-of-Marks annotated screenshot attached (logical screen {screen.screen_width}x{screen.screen_height})."
        if screen.screenshot_jpeg_b64
        else f"No screenshot ({screen.screenshot_error or 'fast-lane/headless'}); prefer headless creators / web.deep_research / app.open / AX+DOM elements."
    )
    return (
        f"ADMIN PROFILE & LEARNED HABITS:\n{prof_lines}\n\n"
        f"ADMIN REQUEST: {goal}\n\n"
        f"{strategy_block}"
        f"{atlas_block}"
        f"{milestone_block}"
        f"{bb_block}"
        f"{brain_block}"
        f"RECENT CONVERSATION:\n{ctx_lines}\n\n"
        f"STEPS TAKEN IN THIS TURN:\n{hist_lines}\n\n"
        f"CURRENT ACTIVE WINDOW: app={screen.window.app_name!r}{dom_note}, title={screen.window.title!r}\n"
        f"SCREEN INFO: {shot_note}\n\n"
        f"GROUNDED UI ELEMENTS (AX + [dom] + [som_visual], logical px):\n{el_lines}\n\n"
        "Return the next StepPlan JSON."
    )


# Includes 100% Free-Tier-Only Gemma 4 models (`gemma-4-*`) right after Flash-Lite
# so Dot has an independent, high-RPD pool even when Gemini Flash hits 20/day free limits.
FALLBACK_GEMINI_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemma-4-26b-a4b-it",
    "gemini-3.8-flash",
    "gemma-4-31b-it",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
)


class GeminiPlanner:
    name = "gemini"

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        max_models_per_call: int = 2,
        brain: Optional[BrainCortex] = None,
    ) -> None:
        self._explicit_model = model
        self._explicit_key = api_key
        self._max_models_per_call = max(1, max_models_per_call)
        self._brain = (
            brain
            if brain is not None
            else (BrainCortex() if os.environ.get("PYTEST_CURRENT_TEST") else get_global_brain())
        )
        self._schema = inline_json_schema(StepPlan)
        self._gemini_system = SYSTEM_INSTRUCTION + _SCHEMA_GUIDE
        self._cooldown_until: dict[str, float] = {}
        self._clients: dict[str, Any] = {}
        self.last_model_used: str = ""

    @property
    def model(self) -> str:
        return (
            self._explicit_model
            or os.environ.get("DOT_MODEL")
            or os.environ.get("PUNI_MODEL")
            or "gemini-3.1-flash-lite"
        ).strip()

    def _get_keys(self) -> list[str]:
        if self._explicit_key:
            return [self._explicit_key.strip()]
        keys = collect_gemini_keys()
        if not keys:
            from pathlib import Path
            from dotenv import load_dotenv

            repo_env = Path(__file__).resolve().parents[5] / ".env"
            load_dotenv(repo_env, override=True)
            load_dotenv(override=True)
            keys = collect_gemini_keys()
        if not keys:
            raise PlannerConfigError(
                free_setup_instructions(),
                hud_label="Add Free AI Key",
            )
        return keys

    def _candidate_models(self) -> list[str]:
        now = time.monotonic()
        ordered = [self.model, *FALLBACK_GEMINI_MODELS]
        dedup = list(dict.fromkeys(ordered))
        ready = [m for m in dedup if now >= self._cooldown_until.get(m, 0.0)]
        pool = ready or dedup
        # Stable sort by learned Synapse speed+reliability score (preserves exact default order on tie!)
        return sorted(pool, key=lambda m: -self._brain.synapse_score("gemini", m))

    def all_models_cooling_down(self) -> bool:
        """Return True when every configured key+model pair is currently in cooldown."""
        try:
            keys = self._get_keys()
        except PlannerConfigError:
            return False
        now = time.monotonic()
        ordered = list(dict.fromkeys([self.model, *FALLBACK_GEMINI_MODELS]))
        for key_idx, _ in enumerate(keys):
            for candidate in ordered:
                ckey = candidate if key_idx == 0 else f"{key_idx}:{candidate}"
                if now >= self._cooldown_until.get(ckey, 0.0):
                    return False
        return True

    def _client_for_key(self, key: str) -> Any:
        client = self._clients.get(key)
        if client is None:
            from google import genai

            client = genai.Client(
                api_key=key,
                http_options={"timeout": 10000, "retry_options": {"attempts": 1}},
            )
            self._clients[key] = client
        return client

    def _call_sync(
        self,
        prompt: str,
        screenshot_b64: Optional[str],
        abort_event: Optional[threading.Event] = None,
    ) -> StepPlan:
        keys = self._get_keys()
        last_err: Optional[Exception] = None
        attempts = 0

        for key_idx, key in enumerate(keys):
            client = self._client_for_key(key)
            for candidate in self._candidate_models():
                if attempts >= self._max_models_per_call:
                    break
                if abort_event is not None and abort_event.is_set():
                    raise asyncio.CancelledError()
                ckey = candidate if key_idx == 0 else f"{key_idx}:{candidate}"
                if time.monotonic() < self._cooldown_until.get(ckey, 0.0):
                    continue
                attempts += 1

                parts: list[dict[str, Any]] = []
                if screenshot_b64:
                    parts.append({"type": "image", "data": screenshot_b64, "mime_type": "image/jpeg"})
                parts.append({"type": "text", "text": prompt})

                t0 = time.monotonic()
                try:
                    interaction = client.interactions.create(
                        model=candidate,
                        system_instruction=self._gemini_system,
                        input=parts,
                        response_format={
                            "type": "text",
                            "mime_type": "application/json",
                        },
                        store=False,
                    )
                    dt_ms = int((time.monotonic() - t0) * 1000)
                    raw = (interaction.output_text or "").strip()
                    if not raw:
                        raise RuntimeError(f"{candidate} returned empty output_text")
                    plan = parse_step_plan_payload(raw)
                    self.last_model_used = candidate
                    self._brain.record_synapse_result(
                        provider="gemini",
                        model=candidate,
                        ok=True,
                        latency_ms=dt_ms,
                        supports_vision=True,
                    )
                    log_trace("planner_ok", provider="gemini", key_slot=key_idx, model=candidate, latency_ms=dt_ms, status=plan.status, verb=plan.hud_verb)
                    return plan
                except Exception as e:
                    dt_ms = int((time.monotonic() - t0) * 1000)
                    kind, cd = classify_provider_error(e)
                    msg = str(e)
                    last_err = e

                    if kind == "vision_unsupported" and screenshot_b64:
                        try:
                            interaction = client.interactions.create(
                                model=candidate,
                                system_instruction=self._gemini_system,
                                input=[{"type": "text", "text": prompt}],
                                response_format={
                                    "type": "text",
                                    "mime_type": "application/json",
                                },
                                store=False,
                            )
                            plan = parse_step_plan_payload(interaction.output_text or "")
                            self.last_model_used = candidate
                            log_trace("planner_ok", provider="gemini-ax", key_slot=key_idx, model=candidate, status=plan.status, verb=plan.hud_verb)
                            return plan
                        except Exception as e2:
                            last_err = e2
                            kind, cd = classify_provider_error(e2)
                            msg = str(e2)

                    if kind == "fatal":
                        log_trace("planner_err", provider="gemini", model=candidate, latency_ms=dt_ms, error=msg)
                        raise

                    is_overload = any(tok in msg.lower() for tok in ("503", "unavailable", "high demand", "overloaded"))
                    if kind == "transient":
                        cd = max(cd, 45.0 if is_overload else 20.0)
                    self._brain.record_synapse_result(
                        provider="gemini",
                        model=candidate,
                        ok=False,
                        latency_ms=dt_ms,
                        supports_vision=True,
                        is_surge_error=is_overload,
                    )
                    self._cooldown_until[ckey] = time.monotonic() + cd
                    if key_idx == 0:
                        self._cooldown_until[candidate] = time.monotonic() + cd
                    log.warning("model %s (%s/%d ms); failing over", candidate, kind, dt_ms)
                    log_trace("planner_failover", provider="gemini", key_slot=key_idx, model=candidate, kind=kind, latency_ms=dt_ms, error=msg[:180])

        assert last_err is not None
        raise last_err

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
        blackboard_text: str = "",
        brain_text: str = "",
        strategy_text: str = "",
    ) -> StepPlan:
        prompt = build_step_prompt(goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text)
        abort_event = threading.Event()
        try:
            return await asyncio.to_thread(self._call_sync, prompt, screen.screenshot_jpeg_b64, abort_event)
        except asyncio.CancelledError:
            abort_event.set()
            raise


_LOOP_HTTP_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Any]" = weakref.WeakKeyDictionary()


def _get_shared_http_client() -> Any:
    """Reuse a keep-alive httpx.AsyncClient per event loop to avoid repeated TLS handshakes."""
    import httpx

    loop = asyncio.get_running_loop()
    client = _LOOP_HTTP_CLIENTS.get(loop)
    if client is None or getattr(client, "is_closed", False):
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(7.5, connect=3.0),
            limits=httpx.Limits(max_keepalive_connections=12, max_connections=24),
        )
        _LOOP_HTTP_CLIENTS[loop] = client
    return client


class OpenAICompatiblePlanner:
    """Works with Ollama, LM Studio, Groq, Cerebras, OpenRouter, Mistral, GitHub Models, or OpenAI."""

    name = "openai-compatible"

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        supports_vision: Optional[bool] = None,
        extra_headers: Optional[dict[str, str]] = None,
        provider_label: str = "openai-compatible",
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("DOT_OPENAI_BASE_URL") or os.environ.get("PUNI_OPENAI_BASE_URL") or "http://127.0.0.1:11434/v1"
        ).rstrip("/")
        self.api_key = (
            api_key or os.environ.get("DOT_OPENAI_API_KEY") or os.environ.get("PUNI_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "ollama"
        )
        self.model = model or os.environ.get("DOT_MODEL") or os.environ.get("PUNI_MODEL") or "qwen2.5vl:7b"
        self.supports_vision = True if supports_vision is None else supports_vision
        self.extra_headers = dict(extra_headers or {})
        self.provider_label = provider_label

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
        blackboard_text: str = "",
        brain_text: str = "",
        strategy_text: str = "",
    ) -> StepPlan:
        import httpx

        prompt = build_step_prompt(goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text)
        headers = {"Authorization": f"Bearer {self.api_key}", **self.extra_headers}
        attach_image = bool(self.supports_vision and screen.screenshot_jpeg_b64)
        use_json_format = True

        client = _get_shared_http_client()
        for _attempt in range(2):
            messages = build_openai_messages(SYSTEM_INSTRUCTION, prompt, screen, attach_image)
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": 1024,
            }
            if self.provider_label == "groq" and "gpt-oss" in self.model:
                payload["reasoning_effort"] = "low"
            if use_json_format:
                payload["response_format"] = {"type": "json_object"}
            t0 = time.monotonic()
            resp = await asyncio.wait_for(
                client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                ),
                timeout=8.0,
            )
            if resp.status_code == 400 and (use_json_format or attach_image):
                body = resp.text.lower()
                if "response_format" in body or "json" in body:
                    use_json_format = False
                    continue
                if attach_image and any(k in body for k in ("image", "vision", "multimodal")):
                    attach_image = False
                    continue
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:220]}")
            data = resp.json()
            dt_ms = int((time.monotonic() - t0) * 1000)
            raw = data["choices"][0]["message"]["content"]
            plan = parse_step_plan_payload(raw)
            log_trace(
                "planner_ok",
                provider=self.provider_label,
                model=self.model,
                latency_ms=dt_ms,
                status=plan.status,
                verb=plan.hud_verb,
            )
            return plan
        raise RuntimeError(f"{self.provider_label} ({self.model}) failed after retry")


_VISUAL_GOAL_RE = re.compile(
    r"\b(click|tap|press|icon|button|tab|thumbnail|screen|see|look|read|what(?:'s|\s+is)\s+on|"
    r"select|photo|image|scroll|left|right|top|bottom|red|blue|green|hand|bar|menu|window|iphone|"
    r"first\s+video|this\s+video|here|chatgpt|book|ticket|train|flight|irctc|ppt|presentation|slides|keynote)\b",
    re.IGNORECASE,
)
_TEXT_FAST_LANE_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|i\s+want\s+to|i\s+wanna|let(?:'s|\s+us))\s+)*"
    r"(?:open|launch|start|search|find|google|youtube|quit|close|volume|mute|unmute|watch|play|put\s+on|listen\s+to|research|draft|write|triage|summarize|monitor|alert|save\s+my)\b",
    re.IGNORECASE,
)


_PURE_APP_OPEN_RE = re.compile(
    r"^(?:(?:please|can\s+you)\s+)?open\s+[A-Za-z0-9][A-Za-z0-9\s._-]{1,30}$",
    re.IGNORECASE,
)


def _prefers_text_fast_lane(goal: str, has_image: bool, history: list[str]) -> bool:
    """Use sub-second Groq/Cerebras for non-visual Step-1 OS/app/web commands even when Screen Recording is ON."""
    if not has_image:
        return True
    if history:
        return False
    g = goal.strip()
    # Pure single-app launches like "open iPhone Mirroring" or "open Opera" need zero vision!
    if _PURE_APP_OPEN_RE.match(g) and not re.search(r"\b(and|inside|in|on|click|select|tab)\b", g, re.IGNORECASE):
        return True
    if _VISUAL_GOAL_RE.search(g):
        return False
    return bool(_TEXT_FAST_LANE_RE.match(g))


def prefers_text_fast_lane(goal: str, has_image: bool, history: list[str]) -> bool:
    return _prefers_text_fast_lane(goal, has_image, history)


class FreeCascadePlanner:
    """Unified zero-limit failover planner: Gemini/Gemma4 -> Free Clouds -> Local AI -> Deterministic Skills."""

    name = "free-cascade"

    def __init__(self, gemini: Optional[GeminiPlanner] = None, brain: Optional[BrainCortex] = None) -> None:
        if brain is not None:
            self._brain = brain
        elif gemini is not None and getattr(gemini, "_brain", None) is not None:
            self._brain = gemini._brain
        elif os.environ.get("PYTEST_CURRENT_TEST"):
            self._brain = BrainCortex()
        else:
            self._brain = get_global_brain()
        self.gemini = gemini or GeminiPlanner(brain=self._brain)
        self._cooldowns: dict[str, float] = {}
        self.last_provider_used: str = ""

    def _is_cool(self, key: str) -> bool:
        return time.monotonic() < self._cooldowns.get(key, 0.0)

    def _mark_cool(self, key: str, seconds: float) -> None:
        if seconds > 0:
            self._cooldowns[key] = time.monotonic() + seconds

    async def _run_endpoint(
        self,
        ep: DiscoveredEndpoint,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str,
        milestones_text: str = "",
        blackboard_text: str = "",
        brain_text: str = "",
        strategy_text: str = "",
    ) -> Optional[StepPlan]:
        ckey = f"{ep.provider_id}:{ep.model}"
        if self._is_cool(ckey):
            return None
        planner = OpenAICompatiblePlanner(
            base_url=ep.base_url,
            api_key=ep.api_key,
            model=ep.model,
            supports_vision=ep.supports_vision,
            extra_headers=ep.extra_headers,
            provider_label=ep.provider_id,
        )
        t0 = time.monotonic()
        try:
            plan = await planner.plan_step(
                goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text
            )
            dt_ms = int((time.monotonic() - t0) * 1000)
            self._brain.record_synapse_result(
                provider=ep.provider_id,
                model=ep.model,
                ok=True,
                latency_ms=dt_ms,
                supports_vision=ep.supports_vision,
            )
            self.last_provider_used = ckey
            return plan
        except asyncio.CancelledError:
            raise
        except Exception as e:
            dt_ms = int((time.monotonic() - t0) * 1000)
            kind, cd = classify_provider_error(e)
            self._brain.record_synapse_result(
                provider=ep.provider_id,
                model=ep.model,
                ok=False,
                latency_ms=dt_ms,
                supports_vision=ep.supports_vision,
                is_surge_error=(kind == "transient"),
            )
            self._mark_cool(ckey, max(cd, 30.0) if kind != "fatal" else 60.0)
            log.warning("%s (%s) unavailable (%s); failing over", ep.label, ep.model, str(e)[:120])
            log_trace("planner_failover", provider=ep.provider_id, model=ep.model, kind=kind, error=str(e)[:180])
            return None

    async def plan_step(
        self,
        goal: str,
        screen: ScreenState,
        history: list[str],
        conversation_context: list[str],
        admin_profile: str = "",
        milestones_text: str = "",
        blackboard_text: str = "",
        brain_text: str = "",
        strategy_text: str = "",
    ) -> StepPlan:
        had_any_ai = False
        last_err: Optional[Exception] = None
        has_image = bool(screen.screenshot_jpeg_b64)
        cloud_eps = configured_free_cloud_endpoints()
        tried_keys: set[str] = set()

        # 0. Fast-lane for text/AX-only steps (or clear non-visual Step-1 OS commands):
        #    Groq/Cerebras respond in ~600-900 ms and save Gemini vision quota for visual steps!
        if _prefers_text_fast_lane(goal, has_image, history):
            for ep in cloud_eps:
                if ep.provider_id not in {"groq", "cerebras"}:
                    continue
                had_any_ai = True
                tried_keys.add(f"{ep.provider_id}:{ep.model}")
                plan = await self._run_endpoint(
                    ep, goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text
                )
                if plan is not None:
                    return plan

        # 1. Google Gemini + Gemma 4 pool (includes 100% Free-Tier Gemma 4 models)
        # Skip immediately (0 ms) if every configured Gemini key+model pair is cooling down
        # OR if Tentacle 5's Provider Surge Breaker detected a Google-wide 503 wave (when vision-capable fallback clouds exist!).
        has_suitable_cloud_alt = (
            any(ep.supports_vision for ep in cloud_eps) if has_image else bool(cloud_eps)
        )
        gemini_surge_bypass = has_suitable_cloud_alt and self._brain.is_provider_surge_open("gemini")
        if self.gemini.all_models_cooling_down() or gemini_surge_bypass:
            had_any_ai = True
        else:
            try:
                gem_kwargs: dict[str, str] = {}
                if milestones_text:
                    gem_kwargs["milestones_text"] = milestones_text
                if blackboard_text:
                    gem_kwargs["blackboard_text"] = blackboard_text
                if brain_text:
                    gem_kwargs["brain_text"] = brain_text
                if strategy_text:
                    gem_kwargs["strategy_text"] = strategy_text
                plan = await self.gemini.plan_step(
                    goal, screen, history, conversation_context, admin_profile, **gem_kwargs
                )
                self.last_provider_used = f"gemini:{self.gemini.last_model_used or self.gemini.model}"
                return plan
            except PlannerConfigError:
                pass
            except asyncio.CancelledError:
                raise
            except Exception as e:
                had_any_ai = True
                last_err = e

        # 2. Remaining Configured Free Cloud OpenAI-compatible providers
        #    Ranked dynamically by Tentacle 5 Synapse health + latency score!
        ordered_cloud = sorted(
            cloud_eps,
            key=lambda ep: (
                (not ep.supports_vision) if has_image else False,
                -self._brain.synapse_score(ep.provider_id, ep.model),
            ),
        )
        for ep in ordered_cloud:
            ckey = f"{ep.provider_id}:{ep.model}"
            if ckey in tried_keys:
                continue
            had_any_ai = True
            plan = await self._run_endpoint(
                ep, goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text
            )
            if plan is not None:
                return plan

        # 3. Auto-discovered Local AI Servers (Ollama / LM Studio / Jan / llama.cpp) unless disabled
        if (os.environ.get("DOT_LOCAL_FALLBACK") or "auto").strip().lower() not in {"0", "false", "off"}:
            local_eps = await discover_local_endpoints()
            for ep in local_eps:
                had_any_ai = True
                plan = await self._run_endpoint(
                    ep, goal, screen, history, conversation_context, admin_profile, milestones_text, blackboard_text, brain_text, strategy_text
                )
                if plan is not None:
                    return plan

        # 4. Zero-API Deterministic OS & AX-Tree Fallback (succeeds even completely offline!)
        local_plan = plan_locally(goal, screen, history)
        if local_plan is not None:
            self.last_provider_used = "local-skill"
            log_trace("planner_ok", provider="local-skill", model="deterministic", status=local_plan.status, verb=local_plan.hud_verb)
            return local_plan

        if not had_any_ai:
            raise PlannerConfigError(free_setup_instructions(), hud_label="Add Free AI Key")
        raise AllProvidersExhaustedError(str(last_err) if last_err else free_setup_instructions())


async def provider_status_report() -> dict[str, Any]:
    """Return non-secret status of all free cloud & local AI providers."""
    gemini_keys = collect_gemini_keys()
    cloud_eps = configured_free_cloud_endpoints()
    local_eps = await discover_local_endpoints(force_refresh=True)
    return {
        "brain_mode": (os.environ.get("DOT_BRAIN") or "auto").strip().lower(),
        "gemini": {
            "configured": bool(gemini_keys),
            "key_count": len(gemini_keys),
            "models": list(FALLBACK_GEMINI_MODELS),
        },
        "free_cloud": [
            {"provider": ep.provider_id, "label": ep.label, "model": ep.model, "vision": ep.supports_vision}
            for ep in cloud_eps
        ],
        "local_servers": [
            {"provider": ep.provider_id, "label": ep.label, "model": ep.model, "vision": ep.supports_vision, "base_url": ep.base_url}
            for ep in local_eps
        ],
        "offline_skill_engine": True,
    }


def make_planner() -> PlannerProvider:
    brain = (os.environ.get("DOT_BRAIN") or os.environ.get("PUNI_BRAIN") or "auto").strip().lower()
    if brain in {"openai", "ollama", "local"}:
        return OpenAICompatiblePlanner()
    return FreeCascadePlanner()
