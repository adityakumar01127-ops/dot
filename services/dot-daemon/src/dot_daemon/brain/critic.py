"""System 3: Async LLM Post-Mortem Self-Critique (`0 ms` user-facing latency).

Whenever a task fails, stalls, gets cancelled by the Admin, hits a reality mismatch,
or succeeds clumsily (>= 6 steps or >= 2 noops), runs a background text-only LLM
post-mortem (~400 tokens, zero images) to question its own process and save:
1. Root cause & optimal shortcut (`critiques` table for Dot Studio inspection)
2. High-confidence `[DO]` / `[AVOID]` general rules (`lessons` table)
3. Compressed optimal strategy skeleton (`strategies` table)
"""
from __future__ import annotations

import logging
from typing import Optional

from .cortex import BrainCortex
from .reflector import StepRecord, _best_scope
from .strategist import TextLLMCaller, _extract_json_dict, call_fast_text_llm

log = logging.getLogger(__name__)

_CRITIC_SYSTEM_PROMPT = (
    "You are Dot's Post-Mortem Self-Critique Engine. Review the completed/failed OS agent run and question its process honestly:\n"
    "1. Why did it fail, get cancelled, hit mismatches, or take too many steps?\n"
    "2. What is the fastest 2-4 step shortcut next time (using high-leverage tools like `browser.dom_type`, "
    "`browser.select_autocomplete`, `browser.switch_tab`, `file.write`, `media.play`, `presentation.create`, `web.deep_research`)?\n"
    "Return ONLY valid JSON:\n"
    '{"root_cause": str, "optimal_shortcut": str, '
    '"lessons": [{"polarity": "do"|"avoid", "action_kind": str, "target_hint": str, "rule": str}], '
    '"optimal_steps": [str]}'
)


class PostMortemCritic:
    """Questions failed, cancelled, or clumsy runs asynchronously and upgrades `brain.db`."""

    def __init__(
        self,
        cortex: BrainCortex,
        text_caller: Optional[TextLLMCaller] = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.cortex = cortex
        self._caller: TextLLMCaller = text_caller or call_fast_text_llm
        self.timeout_s = timeout_s

    def should_critique(
        self,
        *,
        outcome: str,
        steps: list[StepRecord],
        mismatch_count: int = 0,
    ) -> bool:
        if not steps:
            return False
        if outcome in {"stuck", "max_steps", "cancelled", "blocked", "error"}:
            return True
        noops = sum(1 for s in steps if s.changed is False)
        if outcome == "done" and (len(steps) >= 6 or noops >= 2 or mismatch_count >= 1):
            return True
        return False

    async def critique_and_learn(
        self,
        *,
        goal: str,
        outcome: str,
        steps: list[StepRecord],
        mismatch_reasons: Optional[list[str]] = None,
    ) -> Optional[dict]:
        if not self.should_critique(
            outcome=outcome,
            steps=steps,
            mismatch_count=len(mismatch_reasons or []),
        ):
            return None

        primary_app = ""
        primary_domain = ""
        for sr in reversed(steps):
            if not primary_domain and sr.domain:
                primary_domain = sr.domain
            if not primary_app and sr.app_name:
                primary_app = sr.app_name
        s_type, s_key = _best_scope(primary_app, primary_domain)

        step_lines = []
        for s in steps[:16]:
            chg = "" if s.changed is None else f" changed={s.changed}"
            step_lines.append(
                f"  {s.step}. [{s.action_kind}] target={s.target_label!r} -> {s.status}{chg}"
            )
        mm_block = f"\nREALITY_MISMATCHES: {'; '.join((mismatch_reasons or [])[:4])}" if mismatch_reasons else ""
        user_msg = (
            f"GOAL: {goal[:200]}\n"
            f"APP: {primary_app or 'unknown'} | DOMAIN: {primary_domain or 'none'} | OUTCOME: {outcome}\n"
            f"TRAJECTORY ({len(steps)} steps):\n" + "\n".join(step_lines) + mm_block
        )

        try:
            raw = await self._caller(_CRITIC_SYSTEM_PROMPT, user_msg, self.timeout_s)
        except Exception as e:
            log.debug("post-mortem LLM critique skipped: %s", e)
            return None

        parsed = _extract_json_dict(raw or "")
        if not parsed:
            return None

        root_cause = str(parsed.get("root_cause") or "").strip()[:220]
        shortcut = str(parsed.get("optimal_shortcut") or "").strip()[:220]
        if root_cause or shortcut:
            self.cortex.record_critique(
                goal=goal.split("|")[0].strip(),
                app_or_domain=s_key,
                outcome=outcome,
                root_cause=root_cause or "Suboptimal multi-step path",
                optimal_shortcut=shortcut or "Use direct high-leverage primitive",
            )

        saved_lessons = 0
        for item in (parsed.get("lessons") or [])[:3]:
            if not isinstance(item, dict) or not item.get("rule"):
                continue
            self.cortex.upsert_lesson(
                scope_type=s_type,
                scope_key=s_key,
                polarity="avoid" if str(item.get("polarity")).lower() == "avoid" else "do",
                action_kind=str(item.get("action_kind") or "")[:48],
                target_hint=str(item.get("target_hint") or "")[:48],
                rule=str(item["rule"])[:220],
                initial_confidence=0.84,
            )
            saved_lessons += 1

        opt_steps = [str(x).strip()[:48] for x in (parsed.get("optimal_steps") or []) if str(x).strip()]
        if len(opt_steps) >= 2:
            self.cortex.upsert_strategy(
                goal=goal.split("|")[0].strip(),
                app_or_domain=s_key,
                skeleton_steps=opt_steps[:6],
            )

        return {
            "root_cause": root_cause,
            "optimal_shortcut": shortcut,
            "saved_lessons": saved_lessons,
        }
