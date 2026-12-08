"""System 1: Sub-Second Pre-Flight Strategy Debate & Mid-Run Tactical Pivot.

Before Step 1 on complex multi-step tasks, debates two distinct strategies:
- Path A (High-Leverage Direct Shortcut: native creators, headless web, tab switch,
  direct URL, `browser.dom_type`, `browser.select_autocomplete`)
- Path B (Raw Step-by-Step UI Clicking)
Picks the fastest, least fragile path and names the #1 trap to avoid in ~450ms
(hard-capped at 1.4s, with < 1ms deterministic heuristic fallback).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
import os
import re
from typing import Awaitable, Callable, Optional

from .cortex import RecalledWisdom

log = logging.getLogger(__name__)

TextLLMCaller = Callable[[str, str, float], Awaitable[Optional[str]]]


@dataclass
class StrategyContract:
    chosen_approach: str
    rejected_naive_approach: str
    likely_trap: str
    checkpoints: list[str] = field(default_factory=list)
    source: str = "heuristic"  # "llm_debate" | "heuristic"

    def format_for_prompt(self) -> str:
        cks = " -> ".join(self.checkpoints[:4]) if self.checkpoints else ""
        lines = [
            f"- Winning Strategy: {self.chosen_approach}",
            f"- Rejected Naive Path: {self.rejected_naive_approach}",
            f"- #1 Trap to Avoid: {self.likely_trap}",
        ]
        if cks:
            lines.append(f"- Checkpoints: {cks}")
        return "\n".join(lines)[:520]


async def call_fast_text_llm(system_prompt: str, user_prompt: str, timeout_s: float = 1.4) -> Optional[str]:
    """Call the fastest configured text LLM (Groq -> Cerebras -> Gemini Flash-Lite -> OpenRouter -> Local)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None

    import httpx

    from ..planner.free_providers import collect_gemini_keys, configured_free_cloud_endpoints, discover_local_endpoints

    eps = configured_free_cloud_endpoints()
    # Prefer ultra-fast text inference (< 600ms) first
    fast_order = {"groq": 0, "cerebras": 1, "openrouter": 2, "mistral": 3, "github": 4}
    ranked = sorted(eps, key=lambda e: fast_order.get(e.provider_id, 9))

    async def _try_openai_ep(base_url: str, api_key: str, model: str, extra_headers: dict[str, str]) -> Optional[str]:
        headers = {"Authorization": f"Bearer {api_key}", **extra_headers}
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 280,
        }
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code == 200:
                return str(resp.json()["choices"][0]["message"]["content"]).strip()
        return None

    for ep in ranked[:2]:
        try:
            out = await asyncio.wait_for(
                _try_openai_ep(ep.base_url, ep.api_key, ep.model, ep.extra_headers),
                timeout=timeout_s,
            )
            if out:
                return out
        except Exception:
            continue

    gem_keys = collect_gemini_keys()
    if gem_keys:
        try:
            def _gem_sync() -> Optional[str]:
                from google import genai

                client = genai.Client(
                    api_key=gem_keys[0],
                    http_options={"timeout": int(timeout_s * 1000), "retry_options": {"attempts": 1}},
                )
                inter = client.interactions.create(
                    model="gemini-3.1-flash-lite",
                    system_instruction=system_prompt,
                    input=[{"type": "text", "text": user_prompt}],
                    store=False,
                )
                return (inter.output_text or "").strip() or None

            out = await asyncio.wait_for(asyncio.to_thread(_gem_sync), timeout=timeout_s)
            if out:
                return out
        except Exception:
            pass

    if (os.environ.get("DOT_LOCAL_FALLBACK") or "auto").strip().lower() not in {"0", "false", "off"}:
        try:
            locals_found = await discover_local_endpoints(timeout_s=0.2)
            if locals_found:
                ep0 = locals_found[0]
                return await asyncio.wait_for(
                    _try_openai_ep(ep0.base_url, ep0.api_key, ep0.model, ep0.extra_headers),
                    timeout=timeout_s,
                )
        except Exception:
            pass
    return None


def _extract_json_dict(raw: str) -> Optional[dict]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL | re.IGNORECASE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(cleaned[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def build_heuristic_strategy(goal: str, app_name: Optional[str], domain: Optional[str]) -> StrategyContract:
    """Zero-latency (< 1ms) deterministic Strategy Debate when offline or fast-lane times out."""
    g = goal.lower()
    if any(k in g for k in ("train", "flight", "ticket", "book", "irctc", "confirmtkt", "ixigo", "makemytrip")):
        return StrategyContract(
            chosen_approach="Dismiss any modal/language dialog first, use `browser.select_autocomplete` for Origin & Destination codes, verify values stick, then click Search and hand off cleanly on Login/CAPTCHA.",
            rejected_naive_approach="Raw `type.text` + immediate `Return` on AJAX autocomplete boxes (wipes station/airport fields before suggestions load).",
            likely_trap="Clicking blurred inputs behind a blocking modal or ignoring `504 Gateway Timeout` alerts.",
            checkpoints=["Clear blocking modals", "Select Origin & Destination via autocomplete", "Trigger Search & verify results", "Human handoff on Login/CAPTCHA"],
            source="heuristic",
        )
    if any(k in g for k in ("claude", "chatgpt", "gemini", "chat", "message", "whatsapp", "linkedin")):
        return StrategyContract(
            chosen_approach="Switch to existing app/tab (`browser.switch_tab` / `app.open`), use `browser.dom_type` (or focused `type.text`) on the composer input, and visually verify the sent bubble before `done`.",
            rejected_naive_approach="Repeatedly clicking bare coordinates on web chat inputs without typing or opening a duplicate browser.",
            likely_trap="Assuming `click` focused a React/ProseMirror composer or claiming `done` before the message bubble appears.",
            checkpoints=["Focus existing app/tab", "Type via `browser.dom_type`", "Verify message appears on screen"],
            source="heuristic",
        )
    if any(k in g for k in ("html", "dashboard", "csv", "json", "file", "code", "script")):
        return StrategyContract(
            chosen_approach="Use `file.search` + `file.read` to inspect data, then `file.write` + `file.open` directly without slow shell `find` or GUI editors.",
            rejected_naive_approach="Running `shell.exec` `find ~` (times out) or clicking through Finder manually.",
            likely_trap="Writing incomplete placeholder files instead of complete working content.",
            checkpoints=["Locate/read source file", "Write complete output via `file.write`", "Open output for Admin"],
            source="heuristic",
        )
    scope = domain or app_name or "active app"
    return StrategyContract(
        chosen_approach=f"Prefer direct high-leverage OS/DOM primitives (`browser.dom_click`, `browser.dom_type`, `browser.switch_tab`, native creators) inside {scope} and verify each step semantically.",
        rejected_naive_approach="Blind multi-click pixel guessing without verifying field values or modal overlays.",
        likely_trap="Repeating an action that caused `NO_SCREEN_CHANGE` or ignoring validation banners.",
        checkpoints=["Reach target view", "Execute primary input/action", "Verify expected screen outcome"],
        source="heuristic",
    )


_DEBATE_SYSTEM_PROMPT = (
    "You are Dot's Pre-Flight Strategist. Before the agent touches the mouse, compare:\n"
    "Path A: Direct high-leverage tools (`media.play`, `presentation.create`, `document.create_docx`, `spreadsheet.create_xlsx`, "
    "`file.read`/`file.write`, `web.deep_research`, `browser.switch_tab`, `browser.dom_type`, `browser.select_autocomplete`, `url.open`).\n"
    "Path B: Step-by-step GUI clicking.\n"
    "Pick the fastest, fewest-step path and name the #1 trap.\n"
    'Return ONLY JSON: {"chosen_approach": str, "rejected_naive_approach": str, "likely_trap": str, "checkpoints": [str]}'
)


class PreFlightStrategist:
    """System-2 Pre-Flight Strategy Debate + Mid-Run Tactical Pivot."""

    def __init__(self, text_caller: Optional[TextLLMCaller] = None, timeout_s: float = 0.8) -> None:
        self._caller: TextLLMCaller = text_caller or call_fast_text_llm
        self.timeout_s = timeout_s

    def should_debate(self, goal: str, wisdom: RecalledWisdom, step_budget: int) -> bool:
        if step_budget <= 8:
            return False
        # Skip debate overhead if Brain already has a 2x+ verified strategy skeleton!
        if wisdom.strategy_hint and "verified " in wisdom.strategy_hint and not wisdom.strategy_hint.endswith("verified 1x"):
            return False
        return True

    async def debate(
        self,
        goal: str,
        app_name: Optional[str],
        domain: Optional[str],
        wisdom: RecalledWisdom,
    ) -> StrategyContract:
        # Sub-millisecond fast-path: use curated domain heuristic directly whenever recognized
        # (saves ~1.4s per complex run and avoids weak off-tool LLM suggestions).
        g = goal.lower()
        if any(
            k in g
            for k in (
                "train", "flight", "ticket", "book", "irctc", "confirmtkt", "ixigo", "makemytrip",
                "claude", "chatgpt", "gemini", "whatsapp", "linkedin", "html", "dashboard", "csv",
            )
        ):
            return build_heuristic_strategy(goal, app_name, domain)

        prior = wisdom.format_for_prompt(max_chars=260)
        user_msg = (
            f"GOAL: {goal}\n"
            f"CURRENT_APP: {app_name or 'none'} | DOMAIN: {domain or 'none'}\n"
            f"PAST_LESSONS:\n{prior or '(none)'}"
        )
        try:
            raw = await self._caller(_DEBATE_SYSTEM_PROMPT, user_msg, self.timeout_s)
            parsed = _extract_json_dict(raw or "")
            if parsed and parsed.get("chosen_approach"):
                cks = [str(x)[:64] for x in (parsed.get("checkpoints") or []) if x][:4]
                return StrategyContract(
                    chosen_approach=str(parsed["chosen_approach"])[:180],
                    rejected_naive_approach=str(parsed.get("rejected_naive_approach") or "Brittle multi-step pixel clicking")[:140],
                    likely_trap=str(parsed.get("likely_trap") or "Unverified UI state or modal occlusion")[:140],
                    checkpoints=cks,
                    source="llm_debate",
                )
        except Exception as e:
            log.debug("pre-flight LLM debate fell back to heuristic: %s", e)

        return build_heuristic_strategy(goal, app_name, domain)

    async def pivot(
        self,
        goal: str,
        recent_history: list[str],
        mismatch_reason: str,
        app_name: Optional[str],
        domain: Optional[str],
    ) -> str:
        """Question a failing mid-run tactic after 2 mismatches/noops and prescribe a sharp pivot."""
        sys_p = (
            "You are Dot's Self-Critique Pivot Engine. The current tactic failed twice. "
            "In ONE imperative sentence (<= 28 words), tell the agent what different tool or tactic to switch to right now."
        )
        usr_p = (
            f"GOAL: {goal}\nAPP: {app_name} ({domain})\n"
            f"RECENT_STEPS: {'; '.join(recent_history[-3:])}\nFAILURE: {mismatch_reason}"
        )
        try:
            raw = await self._caller(sys_p, usr_p, min(self.timeout_s, 1.2))
            if raw:
                clean = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip().strip('"')
                if len(clean) >= 10:
                    return clean[:200]
        except Exception:
            pass
        return (
            f"Stop repeating the failing action ({mismatch_reason[:80]}); "
            "dismiss any modal/alert first, or switch from coordinate `click` to `browser.dom_type` / `browser.select_autocomplete` / keyboard navigation."
        )
