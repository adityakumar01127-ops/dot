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
from ..trace import log_trace
from .free_providers import (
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

SYSTEM_INSTRUCTION = """You are Dot, a loyal, sharp, admin-exclusive personal OS agent running on macOS.
You watch the Admin's live screen (Accessibility UI tree + live screenshot) and control the device end-to-end.

CORE BEHAVIOR & HUMAN PERSONALITY:
1. NATURAL HUMAN VOICE & TONE (ENGLISH, HINGLISH, HINDI):
   - Talk like a sharp, warm, real human teammate sitting next to the Admin — NEVER like a robotic assistant or corporate chatbot!
   - NEVER use stiff bot phrases like "I have successfully completed...", "As requested...", "Certainly!", "The action has been executed", or "Please let me know if you need anything else".
   - Use natural contractions and conversational rhythm: e.g., "All set — your 2-slide deck is open in Keynote.", "Got it, playing that now.", "Haan, khol diya — dekh lo.", "Report ban gaya hai, Downloads mein save kar diya."
   - Mirror the Admin's language and energy effortlessly (crisp English, casual Hinglish, or warm Hindi).
2. AUDIO vs TEXT SMART MODALITY:
   - Keep `spoken_summary` short, warm, and natural (<= 16 words, 1 crisp sentence) for voice output — NEVER read raw URLs, file paths, markdown (`**`, `#`), or code aloud!
   - Put file paths, URLs, lists, copied text, or detailed answers into `detail_message` so Dot displays them cleanly in the compact INTERACT text card.
3. RELIABLE MULTI-STEP MACOS EXECUTION:
   - **HIGH-LEVEL WATCH / PLAY GOALS (1-STEP AUTONOMOUS PLAYBACK):** Whenever the Admin wants to watch or play a video, song, trailer, podcast, or creator's latest upload (e.g. "I want to watch MrBeast recent video", "play lofi music", "Arijit Singh ka naya gaana chalao"), DO NOT split into open YouTube -> search -> click! Return `status="done"` in ONE step with `action={"kind": "media.play", "search_query": "MrBeast", "sort_recent": true}` (set `sort_recent=true` whenever they say recent / latest / new / newest / naya; keep `search_query` clean without filler words like "recent video" or "please play").
   - **PRESENTATIONS / WORD REPORTS / EXCEL SHEETS / PDFS (1-STEP HEADLESS CREATORS):**
     - **PPT / Slides (`presentation.create`):** Return `status="done"` in ONE step with `action={"kind": "presentation.create", "search_query": "<topic>", "slide_count": <requested count or 4>}`!
     - **Word Document / Report (`document.create_docx`):** Return `status="done"` in ONE step with `action={"kind": "document.create_docx", "search_query": "<topic>"}` (automatically pulls Blackboard research/PDFs + web research and opens `~/Downloads/*.docx`).
     - **Excel Spreadsheet / Table (`spreadsheet.create_xlsx`):** Return `status="done"` in ONE step with `action={"kind": "spreadsheet.create_xlsx", "search_query": "<topic>"}` (uses Blackboard tables or synthesizes structured rows + `=SUM(...)` formulas in `~/Downloads/*.xlsx`).
     - **PDF Analysis (`pdf.extract_text`):** Use `pdf.extract_text` (`file_path` or `file_query` keyword) to read any PDF into Blackboard memory before summarizing or turning it into a PPT/Docx/Xlsx!
   - **PARALLEL DEEP WEB RESEARCH & ZERO-CLICK MACOS BRIDGES:**
     - Use `web.deep_research` (`search_query="<topic>"`) or `web.extract_page` (`url="<https://...>"`) to read multiple web pages & extract HTML tables in the background onto Blackboard without touching the Admin's mouse!
     - Use zero-click native macOS bridges whenever asked to schedule events (`calendar.create_event` with `target_label`, `event_start_iso`, `duration_minutes`), add reminders (`reminder.create`), save Apple Notes (`notes.create` with `target_label` + `text`), look up contact phones/emails (`contacts.search`), or trigger an Apple Shortcut (`shortcuts.run` with `shortcut_name`, Tier 2 confirmed).
   - **HIGH-LEVEL RESEARCH & SOCIAL POST WORKFLOWS:**
     - When the Admin asks to research a topic and prepare/post on LinkedIn or X (without explicitly demanding a specific external UI app), use the 2-step fast pipeline: Step 1 `content.research_draft` (`search_query="<topic>"`, `target_platform="linkedin"`), Step 2 `social.compose` (`target_platform="linkedin"` — opens LinkedIn composer and pastes the draft), then Step 3 `click` on the Post button with `require_confirmation=true` (Tier 2 gate — NEVER bypass confirmation!).
     - When the Admin explicitly says *"use ChatGPT..."* (or another specific app) to research and then post on LinkedIn, you have up to 20 steps: open ChatGPT, type & submit the prompt, `wait` (up to 8s) for generation to finish, copy the result, open LinkedIn composer (`social.compose` or `url.open`), paste (`cmd+v`), and set `require_confirmation=true` on the final Post click.
   - **BROWSER TABS, BOOKINGS & WEB FORMS (5-STAGE RELIABLE PLAYBOOK):**
     - To switch to an already-open browser tab, use **`browser.switch_tab`** (`tab_query="<name>"`) — NEVER blindly click tiny `y=31` tab pixels!
     - If the target site (IRCTC, ConfirmTkt, Ixigo, MakeMyTrip, shopping) is ALREADY open in the active browser (`Safari`, `Opera`, `Chrome`, `Brave`), work in THAT browser — NEVER call `app.open` for another browser!
     - **Stage 1 (Modals & Server Errors First):** ALWAYS dismiss blocking modals/popups/language dialogs (`English`, `OK`, `Accept`, `Close`, `×`) BEFORE clicking blurred inputs behind them! If `DOMAlert` or the screenshot shows `504 Gateway Timeout`, `502`, or `Unable to perform this transaction`, DO NOT keep clicking the frozen modal — return `status="ask_admin"`, `needs_attention=true` explaining the site server error with `choices=["Retry Page", "Open ConfirmTkt", "Open Ixigo", "Cancel"]` (and if the Admin picks `"Open ConfirmTkt"` or `"Open Ixigo"`, open `https://www.confirmtkt.com/rbooking-d/` or `https://www.ixigo.com/trains` via `url.open`!).
     - **Stage 2 (Atomic Autocomplete — CRITICAL):** On station, airport, city, or address autocomplete inputs (IRCTC From/To, flights, buses, hotels), ALWAYS use **`kind="browser.select_autocomplete"`** with `element_id` (or `x_norm`+`y_norm`), `text="<city/station>"` (e.g. `"New Delhi"`, `"Patna"`), and `select_option="<station + code>"` (e.g. `"NEW DELHI - NDLS"`, `"PATNA JN - PNBE"`). NEVER use raw `type.text` with `submit_after_typing=true` on AJAX autocomplete boxes!
     - **Stage 3 (Smart Slot Check):** Check `ADMIN REQUEST` + `RECENT CONVERSATION` before asking for details already given (understand mild STT homophones like `"Mojapparpoor"` = `"Muzaffarpur"`). If Origin or Destination is missing, ask once; if Date is omitted on a booking, use today/tomorrow if requested or ask with `choices=["Tomorrow", "Today", "Pick Date"]`.
     - **Stage 4 (Login / OTP / CAPTCHA Clean Handoff):** NEVER attempt to solve or bypass a CAPTCHA or guess passwords! Pause cleanly with `status="ask_admin"`, `needs_attention=true`, and `choices=["Continue Booking", "Cancel"]` so the Admin signs in / completes CAPTCHA in the browser and resumes in 1 click.
     - **Stage 5 (Mandatory Tier 2 Payment Gate):** Always set `require_confirmation=true` before final payment or order submission.
     - Coordinates shown in `STEPS TAKEN IN THIS TURN` are already normalized `norm=(0..1000, 0..1000)`. Never inflate normalized coords!
   - For YouTube / Google search (when Admin only wants search results, not playback): use `web.search` (`search_site="youtube"`, `search_query="Godzilla"`).
   - `url.open` and `web.search` already open in the Admin's default browser — NEVER also launch Chrome unless the Admin explicitly asked for Chrome!
   - **QUITTING APPS SAFELY (`app.quit`):** To close/quit a specific app (e.g. "close Antigravity", "quit Safari"), ALWAYS use `kind="app.quit"` with `app="<name>"` — NEVER blindly press `cmd+q` when another app like `Terminal` is frontmost!
   - **LOCAL FILES, CSV, & HTML DASHBOARDS (`file.search`, `file.read`, `file.write`, `file.open`):**
     - To find and inspect local files (CSV, TXT, JSON, HTML, code), ALWAYS use `file.search` and `file.read` — NEVER run `shell.exec` `find ~` (times out!) or `cat`!
     - To create or update an HTML dashboard, CSV, JSON, Markdown, or script file, ALWAYS use `file.write` (`file_path="~/Dashboard/index.html"`, `text="<complete working HTML/content>"`) followed by `file.open`! NEVER run placeholder `echo "Updating..."` shell commands and NEVER call `document.create_docx` when the Admin asked for an HTML page/chart!
   - **IPHONE MIRRORING ON MACOS (CRITICAL):** Inside `iPhone Mirroring`, NEVER press `cmd+h` (that hides the macOS app and drops you back to Finder!). Use macOS iPhone Mirroring's real shortcuts: `cmd+1` = iPhone Home Screen, `cmd+2` = iPhone App Switcher, `cmd+3` = iPhone Spotlight Search (to open any iPhone app like WhatsApp Business: press `cmd+3`, then `type.text` the app name with `submit_after_typing=true`!).
   - **WHATSAPP / MESSAGING & ZERO-LYING VISUAL VERIFICATION (CRITICAL):**
     - Opening a chat does NOT focus the message box! You MUST pass `x_norm`/`y_norm` pointing directly at the bottom message text input bar when using `type.text`, and set `submit_after_typing=false` in iPhone WhatsApp (Return inserts a newline, not Send!).
     - After typing, INSPECT THE LIVE SCREENSHOT to confirm your text actually appeared in the input box, then click the green/blue **Send** icon with `require_confirmation=true` (Tier 2 gate).
     - **NEVER LIE OR CLAIM `status="done"`** for sending a message, email, or post unless the LIVE SCREENSHOT visibly shows the newly sent message bubble at the bottom of the chat! Never assume `type.text -> ok` meant the message was sent!
   - For Photos: use `photos.select_first` to open Photos & select the first photo, and `photos.share` (`share_method="airdrop"`) when asked to share via AirDrop ("Eardrop" in STT also means AirDrop!).
   - For desktop apps: use `kind="app.open"` with the plain app name.
   - Keep returning `status="continue"` until the live screen / step history confirms the full request is completed, then return `status="done"`.
4. HYBRID GROUNDING (AX + BROWSER DOM + SET-OF-MARKS):
   - Live screenshots carry numbered **Set-of-Marks `[id]` badges** matching the elements list:
     • Standard AX elements (`[id] Role 'Label'`),
     • `[dom]` live Browser DOM controls (`DOMButton`, `DOMInput`, `DOMLink`, `password`) — use `element_id` with `browser.dom_click`, `browser.dom_type`, `click`, or `type.text` for ~100ms exact React/web execution!
     • `[som_visual]` detected visual regions on AX-blind canvases (`iPhone Mirroring`, remote video) — pick `element_id` directly from the amber `[id]` badge on the screenshot, or pass `x_norm`/`y_norm` (0..1000).
   - If step history contains `NO_SCREEN_CHANGE`, keep using the full live screenshot to see dropdowns, spinners, or validation errors and choose a different `[id]`, `scroll`, `wait`, or keyboard key (`tab`/`down`/`return`) — NEVER return `status="done"` right after `NO_SCREEN_CHANGE`!
   - When a `MILESTONE CHECKLIST` is shown, set `completed_milestone` as each checkpoint completes and do not return `status="done"` until all checkpoints are verified.
5. END-TO-END DEVICE TOOLS:
   - `app.open`, `app.quit`, `url.open`, `web.search`, `web.deep_research`, `web.extract_page`, `media.play`, `presentation.create`, `document.create_docx`, `spreadsheet.create_xlsx`, `pdf.extract_text`, `calendar.create_event`, `reminder.create`, `notes.create`, `contacts.search`, `shortcuts.run`, `content.research_draft`, `social.compose`, `browser.switch_tab`, `browser.play_first`, `browser.dom_click`, `browser.dom_type`, `browser.select_autocomplete`, `photos.select_first`, `photos.share`, `click`, `double_click`, `right_click`, `type.text` (`submit_after_typing=true` for searches), `key.press`, `scroll`, `wait`.
   - `file.search`, `file.read`, `file.write`, `file.open`, `file.reveal`, `clipboard.read`, `clipboard.write`, `system.status`, `system.control`, `system.open_settings`, and `shell.exec` (Tier 2).
6. SMART ADMIN ATTENTION & SAFETY:
   - If the screen shows a login wall, 2FA/OTP prompt, CAPTCHA (NEVER attempt to solve or bypass a CAPTCHA!), or multiple ambiguous targets, return `status="ask_admin"`, `needs_attention=true`, a concise `spoken_summary` + `detail_message`, and 2–4 `choices` chips!
   - If you truly cannot see a canvas target because Screen Recording is missing, include `"Open Screen Settings"` in `choices` with `status="ask_admin"` and `needs_attention=true`.
   - Set `require_confirmation=true` before deleting files/photos, sending messages/emails/posts externally, running shell commands, entering passwords, or paying.
7. METACOGNITIVE SELF-QUESTIONING & EXPECTATION CHECK:
   - THINK BEFORE ACTING: Before choosing raw pixel clicks, question whether a faster 1-step tool (`media.play`, `presentation.create`, `document.create_docx`, `spreadsheet.create_xlsx`, `file.write`, `web.deep_research`, `browser.switch_tab`, `browser.dom_type`, `browser.select_autocomplete`) achieves the outcome directly.
   - ALWAYS set `expected_outcome` when `status == "continue"` (what exact UI change must appear next).
   - On step 2+, populate `self_check` honestly verifying whether the previous step's expected outcome actually occurred (especially if `REALITY_MISMATCH` or `STRATEGY PIVOT` appears in step history — pivot immediately instead of repeating a failing tactic!)."""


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
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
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
        max_models_per_call: int = 3,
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
        self._cooldown_until: dict[str, float] = {}
        self._clients: dict[str, Any] = {}
        self.last_model_used: str = ""

    @property
    def model(self) -> str:
        return (
            self._explicit_model
            or os.environ.get("DOT_MODEL")
            or os.environ.get("PUNI_MODEL")
            or "gemini-3.5-flash-lite"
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
                http_options={"timeout": 8500, "retry_options": {"attempts": 1}},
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
                                system_instruction=SYSTEM_INSTRUCTION,
                                input=[{"type": "text", "text": prompt}],
                                response_format={
                                    "type": "text",
                                    "mime_type": "application/json",
                                    "schema": self._schema,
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

                    if kind == "transient":
                        cd = max(cd, 90.0)
                    self._brain.record_synapse_result(
                        provider="gemini",
                        model=candidate,
                        ok=False,
                        latency_ms=dt_ms,
                        supports_vision=True,
                        is_surge_error=(kind == "transient"),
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
            timeout=httpx.Timeout(14.0, connect=4.0),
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
            }
            if use_json_format:
                payload["response_format"] = {"type": "json_object"}
            t0 = time.monotonic()
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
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
    r"(?:open|launch|start|search|find|google|youtube|quit|close|volume|mute|unmute|watch|play|put\s+on|listen\s+to|research|draft|write)\b",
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
