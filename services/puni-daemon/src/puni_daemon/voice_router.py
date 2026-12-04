"""Hybrid Wake + 10s Follow-up Voice Router driving the Multimodal AgentLoop.

Activation rules (eliminates random background chatter false triggers):
1. Always active for `"stop"` / `"abort"` when busy, and `"confirm"` / `"cancel"` during a Tier 2 gate.
2. When `DORMANT`: activates ONLY if the utterance contains a wake phrase
   (`"hey puni"`, `"hi puni"`, `"ok puni"`, `"puni"`, plus common Whisper variants)
   OR if the user clicked the floating dot (`LISTENING`) / is inside the 10-second
   active follow-up window after an agent turn.
3. Every accepted command runs through `AgentLoop` (live Accessibility Tree +
   live screenshot + multi-step reasoning) and opens a 10s `LISTENING` follow-up
   window so chained commands ("Open Photos" -> "Select first photo" -> "Share it")
   work naturally without repeating "Hey Puni".
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Optional

from .planner.agent import AgentLoop
from .planner.providers import PlannerProvider, make_planner
from .runtime import PuniRuntime
from .safety.tiers import ActionSpec

log = logging.getLogger(__name__)

_WAKE_PREFIX_RE = re.compile(
    r"^(?:hey|hi|hello|okay|ok|yo)?\s*(?:puni|puny|pooni|pony|hepuni|he\s+puni|hay\s+puni)[\s,.:;!?-]*",
    re.IGNORECASE,
)
_WAKE_ANYWHERE_RE = re.compile(
    r"\b(?:hey\s+puni|hi\s+puni|ok\s+puni|hepuni|puni)\b[\s,.:;!?-]*",
    re.IGNORECASE,
)
_CONFIRM_WORDS = frozenset({"confirm", "approve", "yes", "allow", "proceed"})
_DENY_WORDS = frozenset({"cancel", "deny", "no", "reject"})
_STOP_WORDS = frozenset({"stop", "abort", "halt", "sleep", "go to sleep", "nevermind", "never mind"})
_DELETE_TEST_RE = re.compile(r"\bdelete\s+(?:the\s+)?(?:test|demo)\s+file\b", re.IGNORECASE)


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s.,!?'-]", "", text).strip(" .,-!?")


def extract_wake_command(text: str) -> tuple[bool, str]:
    """Return (has_wake_phrase, stripped_command)."""
    m = _WAKE_PREFIX_RE.match(text)
    if m and m.end() > 0:
        return True, text[m.end() :].strip(" .,-!?")
    m2 = _WAKE_ANYWHERE_RE.search(text)
    if m2:
        rest = (text[: m2.start()] + " " + text[m2.end() :]).strip(" .,-!?")
        return True, rest
    return False, text.strip(" .,-!?")


class VoiceIntentRouter:
    def __init__(
        self,
        rt: PuniRuntime,
        planner: Optional[PlannerProvider] = None,
        followup_window_s: float = 10.0,
        require_wake_when_dormant: bool = True,
    ) -> None:
        self.rt = rt
        self.agent = AgentLoop(rt, planner or make_planner())
        self.followup_window_s = followup_window_s
        self.require_wake_when_dormant = require_wake_when_dormant
        self._active_until: float = 0.0
        self._followup_timer: Optional[asyncio.Task] = None
        self._bg_tasks: set[asyncio.Task] = set()
        self.rt.on_client_state_change = self._on_client_state_change

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)
        return t

    def _on_client_state_change(self, state: str) -> None:
        if state == "LISTENING":
            self.open_followup_window(max(self.followup_window_s, 12.0))
        elif state == "DORMANT":
            self.close_followup_window()

    @property
    def in_followup_window(self) -> bool:
        return time.monotonic() < self._active_until or self.rt.hud.state == "LISTENING"

    def open_followup_window(self, duration_s: Optional[float] = None) -> None:
        dur = duration_s if duration_s is not None else self.followup_window_s
        self._active_until = time.monotonic() + dur
        if self._followup_timer and not self._followup_timer.done():
            self._followup_timer.cancel()
        if dur > 0:
            self._followup_timer = self._spawn(self._expire_followup(dur))

    def close_followup_window(self) -> None:
        self._active_until = 0.0
        if self._followup_timer and not self._followup_timer.done():
            self._followup_timer.cancel()

    async def _expire_followup(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            if time.monotonic() >= self._active_until and self.rt.hud.state == "LISTENING":
                await self.rt.set_state("DORMANT")
        except asyncio.CancelledError:
            return

    async def on_transcript(self, text: str, is_final: bool, confidence: Optional[float]) -> None:
        await self.rt.emit_transcript(text, is_final, confidence)
        if not is_final:
            return

        clean = _normalize(text)
        lower = re.sub(r"[^\w\s]", "", clean).strip().lower()
        log.info("voice transcript: %r (clean=%r, conf=%s, state=%s)", text, clean, confidence, self.rt.hud.state)

        if not lower:
            return

        # 1. Voice stop / sleep works anytime
        if lower in _STOP_WORDS:
            self.close_followup_window()
            await self.rt.interrupt("voice")
            return

        # 2. Voice confirmation / denial during an active Tier 2 CONFIRM gate
        pending = self.rt.gate.pending_ids
        if pending:
            words = set(lower.split())
            if words & _CONFIRM_WORDS:
                self.rt.gate.resolve(pending[0], True)
                return
            if words & _DENY_WORDS:
                self.rt.gate.resolve(pending[0], False)
                return
            return

        # 3. Hybrid Wake Gate: require "Hey Puni" ONLY when DORMANT and outside follow-up window
        woke, command = extract_wake_command(clean)
        if self.require_wake_when_dormant and not woke and not self.in_followup_window:
            log.info("ignoring ambient speech while DORMANT (no wake phrase): %r", clean)
            return

        # User said just "Hey Puni" with no command -> open 12s LISTENING window!
        if woke and not command:
            await self.rt.set_state("LISTENING", label="Listening…")
            self.open_followup_window(12.0)
            return

        goal = command if woke else clean

        # 4. Built-in dry-run Tier 2 test phrase
        if _DELETE_TEST_RE.search(goal):
            action = ActionSpec(
                kind="file.delete",
                target_label="Delete puni-demo.txt (dry-run)",
                args={"path": "~/Desktop/puni-demo.txt", "dry_run": True},
            )
            self._spawn(self.rt.router.execute(action))
            return

        # 5. Cancel any previous running goal (barge-in replacement) and run the new multi-step goal
        for t in list(self.rt.barge_in.active_llm_tasks):
            t.cancel()
        if self._followup_timer and not self._followup_timer.done():
            self._followup_timer.cancel()

        async def _run_agent() -> None:
            try:
                outcome = await self.agent.run_goal(goal)
                if outcome in {"done", "cannot_complete", "max_steps"} and self.followup_window_s > 0:
                    await self.rt.set_state("LISTENING", label="Listening…")
                    self.open_followup_window(self.followup_window_s)
                elif self.rt.hud.state != "CONFIRM":
                    await self.rt.set_state("DORMANT")
            except asyncio.CancelledError:
                raise

        self.rt.barge_in.track_llm(self._spawn(_run_agent()))
