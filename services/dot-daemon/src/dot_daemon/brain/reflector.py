"""Tentacle 3: Post-Task Experiential Reflection & Consolidation Engine.

Distills every run (wins, NO_SCREEN_CHANGE recoveries, dead-end traps, and Admin
corrections) into persistent, confidence-scored lessons and strategy skeletons in
`BrainCortex` with zero API token overhead.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Optional

from .cortex import BrainCortex, normalize_scope_key

_ALREADY_OPEN_RE = re.compile(
    r"\b(?:already\s+(?:open(?:ed)?|on|running)(?:\s+in\s+([A-Za-z0-9 ._-]{2,24}))?)\b",
    re.IGNORECASE,
)
_USE_INSTEAD_RE = re.compile(
    r"\buse\s+([A-Za-z0-9 ._-]{2,24})\s+(?:instead\s+of|not)\s+([A-Za-z0-9 ._-]{2,24})\b",
    re.IGNORECASE,
)
_DONT_ACTION_RE = re.compile(
    r"\b(?:don'?t|do\s+not|never)\s+(press\s+enter|submit|click\s+[A-Za-z0-9 _-]{2,28}|close\s+[A-Za-z0-9 _-]{2,24})\b",
    re.IGNORECASE,
)


@dataclass
class StepRecord:
    step: int
    app_name: str
    domain: str
    action_kind: str
    target_label: str
    status: str  # "ok" | "error" | "denied" | "aborted"
    changed: Optional[bool] = None  # None for non-visual primitives; True/False for diff-verified UI actions
    detail: str = ""


def _best_scope(app_name: str, domain: str) -> tuple[str, str]:
    dom = normalize_scope_key(domain)
    if dom and "." in dom:
        return "domain", dom
    app = normalize_scope_key(app_name)
    if app:
        return "app", app
    return "global", "global"


class ReflectionEngine:
    """Zero-quota deterministic trace distiller turning experience into operational rules."""

    def __init__(self, cortex: BrainCortex) -> None:
        self.cortex = cortex

    def reflect_episode(
        self,
        *,
        goal: str,
        outcome: str,
        steps: list[StepRecord],
        duration_ms: int,
        recalled_lesson_ids: Optional[list[int]] = None,
    ) -> dict[str, int]:
        primary_app = ""
        primary_domain = ""
        for sr in reversed(steps):
            if not primary_domain and sr.domain:
                primary_domain = sr.domain
            if not primary_app and sr.app_name:
                primary_app = sr.app_name

        noop_count = sum(1 for s in steps if s.changed is False)
        self.cortex.record_episode(
            goal=goal,
            primary_app=primary_app,
            domain=primary_domain,
            outcome=outcome,
            steps=len(steps),
            noops=noop_count,
            duration_ms=duration_ms,
            trajectory=[asdict(s) for s in steps],
        )

        lessons_added = 0
        # 1. Pain-to-Skill Distillation: Step i failed/no-op -> Step j (i+1 or i+2) recovered!
        for i, bad in enumerate(steps):
            is_fail = (bad.changed is False) or (bad.status == "error")
            if not is_fail or bad.action_kind in {"wait", "scroll"}:
                continue
            recovery: Optional[StepRecord] = None
            for j in range(i + 1, min(len(steps), i + 3)):
                cand = steps[j]
                if cand.status == "ok" and cand.changed is True and cand.action_kind != "wait":
                    if cand.action_kind != bad.action_kind or cand.target_label != bad.target_label:
                        recovery = cand
                        break
            if recovery is not None and (recovery.target_label or "").strip().lower() not in {
                "new tab", "tab overview", "show sidebar", "reload this page", "go back", "go forward"
            } and "new tab" not in (recovery.detail or "").lower():
                s_type, s_key = _best_scope(recovery.app_name or bad.app_name, recovery.domain or bad.domain)
                tgt = (recovery.target_label or bad.target_label or "control")[:48]
                if recovery.action_kind != bad.action_kind:
                    do_rule = (
                        f"Use `{recovery.action_kind}` directly instead of `{bad.action_kind}` "
                        f"for {tgt!r} (verified working recovery)."
                    )
                    avoid_rule = (
                        f"Avoid `{bad.action_kind}` on {tgt!r} (causes NO_SCREEN_CHANGE); "
                        f"switch directly to `{recovery.action_kind}`."
                    )
                else:
                    do_rule = f"Target {recovery.target_label!r} (`{recovery.action_kind}`) instead of {bad.target_label!r}."
                    avoid_rule = f"Avoid clicking/typing {bad.target_label!r} (occluded or inactive); use {recovery.target_label!r}."

                self.cortex.upsert_lesson(
                    scope_type=s_type,
                    scope_key=s_key,
                    polarity="do",
                    action_kind=recovery.action_kind,
                    target_hint=tgt,
                    rule=do_rule,
                    initial_confidence=0.76,
                )
                self.cortex.upsert_lesson(
                    scope_type=s_type,
                    scope_key=s_key,
                    polarity="avoid",
                    action_kind=bad.action_kind,
                    target_hint=bad.target_label[:48],
                    rule=avoid_rule,
                    initial_confidence=0.72,
                )
                lessons_added += 2

        # 2. Unrecovered Dead-End Trap Learning (2+ repeated NO_SCREEN_CHANGE on same kind)
        if outcome in {"stuck", "max_steps", "cancelled", "error"}:
            fail_counts: dict[tuple[str, str, str, str], int] = {}
            for s in steps:
                if s.changed is False and s.action_kind not in {"wait", "scroll"}:
                    st, sk = _best_scope(s.app_name, s.domain)
                    key = (st, sk, s.action_kind, (s.target_label or "")[:40])
                    fail_counts[key] = fail_counts.get(key, 0) + 1
            for (st, sk, ak, tgt), cnt in fail_counts.items():
                if cnt >= 2:
                    alt = (
                        "`browser.dom_type` / `browser.select_autocomplete`"
                        if ak in {"click", "type.text"}
                        else "dismissing blocking modals or scrolling first"
                    )
                    self.cortex.upsert_lesson(
                        scope_type=st,
                        scope_key=sk,
                        polarity="avoid",
                        action_kind=ak,
                        target_hint=tgt,
                        rule=f"Repeated `{ak}` on {tgt or 'target'!r} produced zero effect ({cnt}x); try {alt}.",
                        initial_confidence=0.74,
                    )
                    lessons_added += 1

        # 3. Admin Correction Extraction from Goal / Follow-Up Updates
        lessons_added += self._extract_admin_corrections(goal, primary_app, primary_domain)

        # 4. Clean Winning Strategy Consolidation + Lesson Reinforcement / Decay
        clean_win = outcome == "done"
        if clean_win:
            effective_steps = [
                f"{s.action_kind}({(s.target_label or '')[:26]})" if s.target_label else s.action_kind
                for s in steps
                if s.status == "ok" and s.changed is not False and s.action_kind != "wait"
            ]
            if len(effective_steps) >= 2:
                _, scope_k = _best_scope(primary_app, primary_domain)
                self.cortex.upsert_strategy(
                    goal=goal.split("|")[0].strip(),
                    app_or_domain=scope_k,
                    skeleton_steps=effective_steps,
                )
            if recalled_lesson_ids:
                self.cortex.reinforce_lessons(recalled_lesson_ids, delta=0.07)
        elif outcome in {"stuck", "max_steps"} and recalled_lesson_ids and noop_count >= 3:
            self.cortex.decay_lessons(recalled_lesson_ids, penalty=0.16)

        return {"lessons_added": lessons_added, "noops": noop_count}

    def _extract_admin_corrections(self, goal: str, app_name: str, domain: str) -> int:
        added = 0
        st, sk = _best_scope(app_name, domain)

        m_use = _USE_INSTEAD_RE.search(goal)
        if m_use:
            preferred, rejected = m_use.group(1).strip(), m_use.group(2).strip()
            self.cortex.upsert_lesson(
                scope_type="global",
                scope_key="global",
                polarity="do",
                action_kind="app.open",
                target_hint=preferred,
                rule=f"Admin prefers `{preferred}` instead of `{rejected}`.",
                initial_confidence=0.88,
            )
            added += 1

        m_open = _ALREADY_OPEN_RE.search(goal)
        if m_open and "| Admin" in goal:
            where = (m_open.group(1) or app_name or "active browser").strip()
            self.cortex.upsert_lesson(
                scope_type=st,
                scope_key=sk,
                polarity="do",
                action_kind="browser.switch_tab",
                target_hint=where,
                rule=f"Work directly in already-open `{where}` window/tab instead of re-opening a new browser.",
                initial_confidence=0.84,
            )
            added += 1

        m_dont = _DONT_ACTION_RE.search(goal)
        if m_dont:
            forbidden = m_dont.group(1).strip()
            self.cortex.upsert_lesson(
                scope_type=st,
                scope_key=sk,
                polarity="avoid",
                rule=f"Admin instruction: do not {forbidden}.",
                initial_confidence=0.88,
            )
            added += 1
        return added
