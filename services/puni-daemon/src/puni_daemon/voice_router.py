"""Phase 1 voice intent router: connects live STT transcripts to HUD feedback,
Tier 1 app launching, voice confirmation of Tier 2 gates, and voice interrupts.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

from .runtime import PuniRuntime
from .safety.tiers import ActionSpec

log = logging.getLogger(__name__)

_OPEN_RE = re.compile(
    r"(?:^|\b)(?:open|launch)\s+(?:up\s+)?(?:the\s+|a\s+|an\s+)?([a-z0-9 _.-]{1,40})$",
    re.IGNORECASE,
)
_CONFIRM_WORDS = frozenset({"confirm", "approve", "yes", "allow", "proceed"})
_DENY_WORDS = frozenset({"cancel", "deny", "no", "reject"})
_STOP_WORDS = frozenset({"stop", "abort", "halt", "nevermind", "never mind"})
_DELETE_TEST_RE = re.compile(r"\bdelete\s+(?:the\s+)?(?:test|demo)\s+file\b", re.IGNORECASE)


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s.-]", "", text).strip(" .,-")


class VoiceIntentRouter:
    def __init__(self, rt: PuniRuntime, echo_hold_s: float = 1.6) -> None:
        self.rt = rt
        self.echo_hold_s = echo_hold_s
        self._bg_tasks: set[asyncio.Task] = set()

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)
        return t

    async def on_transcript(self, text: str, is_final: bool, confidence: Optional[float]) -> None:
        await self.rt.emit_transcript(text, is_final, confidence)
        if not is_final:
            return
        clean = _normalize(text)
        lower = clean.lower()
        log.info("voice transcript: %r (clean=%r, conf=%s)", text, clean, confidence)

        if not lower:
            if self.rt.hud.state == "LISTENING":
                await self.rt.set_state("DORMANT")
            return

        # 1. Voice kill-switch / stop
        if lower in _STOP_WORDS:
            await self.rt.interrupt("voice")
            return

        # 2. Voice resolution of an active Tier 2 CONFIRM gate
        pending = self.rt.gate.pending_ids
        if pending:
            first_word = lower.split()[0]
            if lower in _CONFIRM_WORDS or first_word in _CONFIRM_WORDS:
                self.rt.gate.resolve(pending[0], True)
                return
            if lower in _DENY_WORDS or first_word in _DENY_WORDS:
                self.rt.gate.resolve(pending[0], False)
                return
            # Unrelated speech while CONFIRM is open leaves the gate untouched.
            return

        # 3. Safe dry-run Tier 2 test phrase ("delete test file")
        if _DELETE_TEST_RE.search(lower):
            action = ActionSpec(
                kind="file.delete",
                target_label="Delete puni-demo.txt (dry-run)",
                args={"path": "~/Desktop/puni-demo.txt", "dry_run": True},
            )
            self._spawn(self.rt.router.execute(action))
            return

        # 4. Tier 1: "open <App>" (matches anywhere after wake phrase like "Hepuni. Open YouTube")
        m = _OPEN_RE.search(clean)
        if m:
            app_name = re.sub(r"^(?:the|a|an)\s+", "", m.group(1).strip(" .,-"), flags=re.IGNORECASE)
            if app_name:
                action = ActionSpec(kind="app.open", target_label=f"Opening {app_name}", args={"app": app_name})
                self._spawn(self.rt.router.execute(action))
                return

        # 5. Default visual echo in the HUD pill, tracked so barge-in cancels it
        async def _echo() -> None:
            try:
                await self.rt.set_state("ACTING", label=f"“{clean}”"[:48])
                await asyncio.sleep(self.echo_hold_s)
                if self.rt.hud.state == "ACTING":
                    await self.rt.set_state("DORMANT")
            except asyncio.CancelledError:
                raise

        self.rt.barge_in.track_llm(self._spawn(_echo()))
