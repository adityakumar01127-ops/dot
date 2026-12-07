"""Multilingual + Admin-Biometric Voice & Text Router driving `AgentLoop`.

Security & reliability guarantees (updated from live test audit):
1. Wake Phrase (`"Hey Dot"` / `"Hi Dot"` / `"Ok Dot"` / `"Suno Dot"` / `"हे डॉट"`):
   Always requires a greeting prefix before `"Dot"` so normal words like `"polka dot"`
   never wake the agent while DORMANT.
2. Unknown speaker (`band == "stranger"`): Silent Shield — sets `locked=True` red
   dot badge, records encrypted audit entry, executes nothing, makes zero noise.
3. Follow-Up Noise Filter: Rejects low-confidence fragments (`conf < 0.45`) and
   punctuation-only noise (`"!"`) during active follow-up windows so ambient speech
   cannot hijack running tasks.
4. Screen Recording Onboarding: Clicking `"Open Screen Settings"` in `INTERACT`
   launches System Settings directly to Privacy & Security > Screen Recording.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Callable, Optional, Sequence

from .audio.earcons import play_earcon
from .planner.agent import AgentLoop
from .planner.providers import PlannerProvider, make_planner
from .runtime import DotRuntime
from .safety.tiers import ActionSpec
from .scheduler import TaskRecord, TaskScheduler
from .security.memory import AdminBehaviorStore
from .security.playbooks import PlaybookStore
from .security.speaker_id import AdminAuthGate, SpeakerCheck
from .security.touch_id import verify_device_owner
from .security.vault import AdminVault
from .trace import log_trace

log = logging.getLogger(__name__)

# Require greeting + "Dot" so everyday English words ("dot com", "polka dot") never wake Dot.
_WAKE_PREFIX_RE = re.compile(
    r"^(?:hey|hi|hello|okay|ok|yo|suno|अरे|हे|सुनो)\s+"
    r"(?:dot|dott|daat|dart|dort|डॉट)[\s,.:;!?।-]*",
    re.IGNORECASE,
)
_WAKE_ANYWHERE_RE = re.compile(
    r"(?:\b(?:hey\s+dot|hi\s+dot|ok\s+dot|okay\s+dot|suno\s+dot)\b|(?:हे|सुनो|अरे)\s*डॉट)[\s,.:;!?।-]*",
    re.IGNORECASE,
)

_CONFIRM_WORDS = frozenset({
    "confirm", "approve", "yes", "allow", "proceed",
    "haan", "ha", "han", "ji", "हां", "हाँ", "जी",
})
_CONFIRM_PHRASES = ("kar do", "bhej do", "kr do", "कर दो", "भेज दो")

_DENY_WORDS = frozenset({
    "cancel", "deny", "no", "reject",
    "nahi", "nahin", "na", "नहीं", "ना", "कैंसिल",
})
_DENY_PHRASES = ("mat karo", "mat bhejo", "मत करो", "मत भेजो")

_STOP_WORDS = frozenset({
    "stop", "abort", "halt", "sleep", "bye", "goodbye", "ruko", "बस", "रुको",
})
_STOP_PHRASES = (
    "go to sleep", "nevermind", "never mind", "stop listening",
    "standby", "stand by", "chup raho", "so jao",
    "ruk jao", "band karo", "रुक जाओ", "बंद करो",
    "bye man", "bye dot", "stop it", "stop dot",
)
_INCOMPLETE_VERBS = frozenset({
    "open", "close", "play", "watch", "search", "click", "find", "send", "type", "delete",
})

_DELETE_TEST_RE = re.compile(r"\bdelete\s+(?:the\s+)?(?:test|demo)\s+file\b", re.IGNORECASE)
_ENROLL_RE = re.compile(r"\b(?:enroll|register|save)\s+(?:my\s+)?(?:admin\s+)?voice\b", re.IGNORECASE)
_GUEST_ON_RE = re.compile(r"\b(?:allow|enable|start)\s+guest(?:\s+mode|\s+access)?\b", re.IGNORECASE)
_LOCK_RE = re.compile(r"\block\s+dot\b", re.IGNORECASE)

# Zero-latency deterministic shortcuts (execute cleanly without burning cloud AI quota)
_CLOSE_TAB_RE = re.compile(r"^(?:please\s+)?close\s+(?:the\s+|this\s+)?(?:current\s+)?(?:opened\s+|open\s+)?(?:tab|window)\b", re.IGNORECASE)
_NEW_TAB_RE = re.compile(r"^(?:please\s+)?(?:open\s+(?:a\s+)?)?new\s+tab\b", re.IGNORECASE)
_RELOAD_RE = re.compile(r"^(?:please\s+)?(?:reload|refresh)(?:\s+(?:this\s+|the\s+)?page|\s+tab)?$", re.IGNORECASE)
_BACK_RE = re.compile(r"^(?:please\s+)?go\s+back\b", re.IGNORECASE)
_SCROLL_DOWN_RE = re.compile(r"^(?:please\s+)?(?:scroll\s+down|neeche\s+scroll\s+karo|niche\s+scroll\s+karo)$", re.IGNORECASE)
_SCROLL_UP_RE = re.compile(r"^(?:please\s+)?(?:scroll\s+up|upar\s+scroll\s+karo|uppar\s+scroll\s+karo)$", re.IGNORECASE)
_VOL_PCT_RE = re.compile(r"\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?", re.IGNORECASE)
_VOL_UP_RE = re.compile(r"^(?:volume\s+up|turn\s+up\s+(?:the\s+)?volume|louder|aawaz\s+badhao)$", re.IGNORECASE)
_VOL_DOWN_RE = re.compile(r"^(?:volume\s+down|turn\s+down\s+(?:the\s+)?volume|quieter|aawaz\s+kam\s+karo)$", re.IGNORECASE)
_MUTE_RE = re.compile(r"^(?:mute|chup|silent)(?:\s+(?:volume|audio|sound))?$", re.IGNORECASE)
_UNMUTE_RE = re.compile(r"^(?:unmute)(?:\s+(?:volume|audio|sound))?$", re.IGNORECASE)
_MEDIA_PAUSE_RE = re.compile(r"^(?:pause|play|resume)(?:\s+(?:video|music|song|media|playback))?$", re.IGNORECASE)
_NEXT_TRACK_RE = re.compile(r"^(?:next\s+(?:track|song|video)|agla\s+(?:gaana|video))$", re.IGNORECASE)
_PREV_TRACK_RE = re.compile(r"^(?:prev(?:ious)?\s+(?:track|song)|pichla\s+gaana)$", re.IGNORECASE)
_DARK_MODE_RE = re.compile(r"^(?:toggle\s+|switch\s+)?(?:dark|light)\s+mode$", re.IGNORECASE)

_ENROLL_PROMPTS = [
    "Phrase 1/3 (English): Speak naturally — “Hey Dot, open my workspace and check updates.”",
    "Phrase 2/3 (Hinglish): Speak naturally — “Hey Dot, Photos kholo aur pehli photo dikhao.”",
    "Phrase 3/3 (Security): Speak naturally — “Mera device sirf mere aawaz se chalna chahiye.”",
]

MIN_FOLLOWUP_CONFIDENCE = 0.54


def strip_tts_echo(transcript: str, last_spoken: str) -> str:
    """Strip leading/full self-TTS speaker bleed from a newly transcribed utterance."""
    if not last_spoken or not transcript:
        return transcript
    spoken_clean = re.sub(r"[^\w\s\u0900-\u097F]", "", last_spoken).strip().lower()
    if len(spoken_clean) < 6:
        return transcript
    # Match word-by-word prefix against Dot's last spoken sentence
    spoken_words = spoken_clean.split()
    raw_words = transcript.split()
    matched = 0
    for rw, sw in zip(raw_words, spoken_words):
        if re.sub(r"[^\w\u0900-\u097F]", "", rw).lower() == sw:
            matched += 1
        else:
            break
    if matched >= max(3, int(len(spoken_words) * 0.7)):
        return " ".join(raw_words[matched:]).strip(" .,-!?।")
    return transcript


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s.,!?'\u0900-\u097F।-]", "", text).strip(" .,-!?।")


def _has_real_words(text: str) -> bool:
    return len(re.findall(r"[A-Za-z0-9\u0900-\u097F]", text)) >= 2


def _matches_any(lower: str, words: frozenset[str], phrases: tuple[str, ...]) -> bool:
    tokens = set(lower.split())
    if tokens & words:
        return True
    return any(p in lower for p in phrases)


def extract_wake_command(text: str) -> tuple[bool, str]:
    """Return (has_wake_phrase, stripped_command) across English, Hinglish, and हिंदी."""
    m = _WAKE_PREFIX_RE.match(text)
    if m and m.end() > 0:
        return True, text[m.end() :].strip(" .,-!?।")
    m2 = _WAKE_ANYWHERE_RE.search(text)
    if m2:
        rest = (text[: m2.start()] + " " + text[m2.end() :]).strip(" .,-!?।")
        return True, rest
    return False, text.strip(" .,-!?।")


class VoiceIntentRouter:
    def __init__(
        self,
        rt: DotRuntime,
        planner: Optional[PlannerProvider] = None,
        vault: Optional[AdminVault] = None,
        auth_gate: Optional[AdminAuthGate] = None,
        memory: Optional[AdminBehaviorStore] = None,
        samples_provider: Optional[Callable[[], Sequence[float]]] = None,
        owner_verifier: Callable[[str], asyncio.Future | object] = verify_device_owner,
        followup_window_s: float = 10.0,
        require_wake_when_dormant: bool = True,
    ) -> None:
        self.rt = rt
        self.vault = vault
        self.auth_gate = auth_gate
        self.memory = memory or (AdminBehaviorStore(vault) if vault else None)
        self.playbooks = PlaybookStore(vault) if vault else None
        self.samples_provider = samples_provider
        self._owner_verifier = owner_verifier
        self.agent = AgentLoop(rt, planner or make_planner(), memory=self.memory, playbooks=self.playbooks)
        self.scheduler = TaskScheduler(self._run_scheduled_goal, on_all_idle=self._on_scheduler_idle)
        self.followup_window_s = followup_window_s
        self.require_wake_when_dormant = require_wake_when_dormant
        self._active_until: float = 0.0
        self._followup_timer: Optional[asyncio.Task] = None
        self._bg_tasks: set[asyncio.Task] = set()
        self._pending_uncertain_goal: Optional[str] = None
        self._enroll_buffer: Optional[list[list[float]]] = None
        self.rt.on_client_state_change = self._on_client_state_change
        self.rt.on_user_input = self.on_user_input
        self.rt.on_interrupt = lambda reason: self.scheduler.cancel_all(reason)
        self.rt._scheduler = self.scheduler  # type: ignore[attr-defined]

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)
        return t

    def _earcons_enabled(self) -> bool:
        if self.vault is None:
            return True
        try:
            return bool(self.vault.load().earcons_enabled)
        except Exception:
            return True

    def _on_client_state_change(self, state: str) -> None:
        if state in {"LISTENING", "INTERACT"}:
            if state == "LISTENING":
                play_earcon("wake", enabled=self._earcons_enabled())
            self.open_followup_window(max(self.followup_window_s, 12.0))
        elif state == "DORMANT":
            self.close_followup_window()

    @property
    def in_followup_window(self) -> bool:
        # Never allow un-woken ambient chatter to hijack an actively running ACTING task
        # (woken commands like "Hey Dot, ..." and typed/Studio commands still dispatch concurrently!).
        if self.rt.hud.state == "ACTING":
            return False
        return time.monotonic() < self._active_until or self.rt.hud.state in {"LISTENING", "INTERACT"}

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

    async def _check_speaker(self) -> SpeakerCheck:
        if self.auth_gate is None or self.samples_provider is None:
            return SpeakerCheck(verified=True, band="unenrolled", score=1.0)
        samples = self.samples_provider()
        if not samples:
            return SpeakerCheck(verified=True, band="unenrolled", score=1.0)
        return await asyncio.to_thread(self.auth_gate.verify_samples, samples)

    # --- Typed & Chip input from the INTERACT card -----------------------------
    async def on_user_input(self, text: str, source: str = "typed") -> None:
        clean = text.strip()
        if not clean:
            return
        lower = clean.lower()

        if lower == "cancel":
            self._pending_uncertain_goal = None
            self._enroll_buffer = None
            if hasattr(self.agent, "clear_pending_workflow"):
                self.agent.clear_pending_workflow()
            await self.rt.set_state("DORMANT")
            return

        if lower == "open screen settings":
            await self.rt.router.execute(
                ActionSpec(kind="system.open_settings", args={"pane": "screen_recording"})
            )
            await self.rt.set_state(
                "INTERACT",
                label="Screen Recording",
                message="Toggle Screen Recording ON for your terminal / IDE, then resume Dot.",
            )
            return

        if lower == "touch id unlock":
            ok = await self._owner_verifier("Unlock Dot Admin Session")  # type: ignore[misc]
            if ok and self.auth_gate is not None:
                self.auth_gate.mark_owner_authenticated(180.0)
                pending = self._pending_uncertain_goal
                self._pending_uncertain_goal = None
                if pending:
                    self._start_goal(pending, input_source="voice")
                else:
                    await self.rt.set_state("LISTENING", label="Admin unlocked")
                    self.open_followup_window(12.0)
            else:
                await self.rt.set_state("DORMANT", label="Unlock cancelled", locked=True)
            return

        if clean.isdigit() and self.vault is not None and self.vault.has_pin():
            if self.vault.verify_pin(clean):
                if self.auth_gate is not None:
                    self.auth_gate.mark_owner_authenticated(180.0)
                pending = self._pending_uncertain_goal
                self._pending_uncertain_goal = None
                if pending:
                    self._start_goal(pending, input_source="voice")
                else:
                    await self.rt.set_state("INTERACT", label="Admin Unlocked", message="PIN verified. Ready.")
                return
            if self._pending_uncertain_goal is not None:
                self.vault.record_audit(actor="stranger", event="bad_pin")
                await self.rt.set_state(
                    "INTERACT",
                    label="Invalid PIN",
                    message="Incorrect PIN. Try again or tap Touch ID Unlock.",
                    choices=["Touch ID Unlock", "Cancel"],
                    attention=True,
                )
                return

        if _ENROLL_RE.search(lower) or lower == "enroll voice":
            await self._begin_voice_enrollment()
            return

        if self.memory is not None:
            self.memory.observe_utterance(clean)
        self._start_goal(clean, input_source=source)

    async def _begin_voice_enrollment(self) -> None:
        if self.vault is not None and self.vault.is_voice_enrolled:
            ok = await self._owner_verifier("Re-enroll Dot Admin Voiceprint")  # type: ignore[misc]
            if not ok:
                await self.rt.set_state("DORMANT", label="Enrollment denied", locked=True)
                return
        self._enroll_buffer = []
        await self.rt.set_state(
            "INTERACT",
            label="Voice Enrollment (1/3)",
            message=_ENROLL_PROMPTS[0],
            choices=["Cancel"],
            attention=True,
        )

    async def _handle_enrollment_step(self) -> None:
        assert self._enroll_buffer is not None
        if self.auth_gate is None or self.samples_provider is None or self.vault is None:
            self._enroll_buffer = None
            return
        samples = self.samples_provider()
        if len(samples) < 16_000:
            idx = len(self._enroll_buffer)
            await self.rt.set_state(
                "INTERACT",
                label=f"Too short ({idx + 1}/3)",
                message=f"Please speak a full sentence (~3s).\n{_ENROLL_PROMPTS[idx]}",
                choices=["Cancel"],
                attention=True,
            )
            return
        emb = await asyncio.to_thread(self.auth_gate.extract_embedding, samples)
        self._enroll_buffer.append(emb)
        step = len(self._enroll_buffer)
        if step < 3:
            await self.rt.set_state(
                "INTERACT",
                label=f"Voice Enrollment ({step + 1}/3)",
                message=_ENROLL_PROMPTS[step],
                choices=["Cancel"],
                attention=True,
            )
            return
        self.vault.save_voice_embeddings(self._enroll_buffer)
        self.vault.record_audit(actor="admin", event="voice_enrolled_hud", detail="3 phrases")
        self._enroll_buffer = None
        msg = "Admin voiceprint encrypted & active. Dot now responds exclusively to your voice."
        await self.rt.set_state("INTERACT", label="Admin Voice Locked ✓", message=msg)
        if self.rt.tts is not None:
            await self.rt.tts.speak("You're all set — I'll only listen to your voice now.")

    # --- Spoken transcript handler ---------------------------------------------
    async def on_transcript(self, text: str, is_final: bool, confidence: Optional[float]) -> None:
        # Never execute live voice commands while Dot Studio is recording an enrollment phrase!
        if time.monotonic() < getattr(self.rt, "_enroll_mute_until", 0.0):
            return
        await self.rt.emit_transcript(text, is_final, confidence)
        if not is_final:
            return

        clean = _normalize(text)
        # Strip Dot's own recent TTS speaker echo if it bled into the start of the utterance
        if self.rt.tts is not None:
            last_spoken = getattr(self.rt.tts, "last_spoken_text", "")
            ended_at = getattr(self.rt.tts, "last_ended_monotonic", 0.0)
            if last_spoken and (self.rt.tts.is_playing or (time.monotonic() - ended_at) <= 6.0):
                stripped = strip_tts_echo(clean, last_spoken)
                if stripped != clean:
                    log.info("stripped self-TTS echo prefix: %r -> %r", clean, stripped)
                    clean = stripped
        lower = re.sub(r"[^\w\s\u0900-\u097F]", "", clean).strip().lower()
        log.info("voice transcript: %r (clean=%r, conf=%s, state=%s)", text, clean, confidence, self.rt.hud.state)

        if not lower or not _has_real_words(clean):
            return

        if self._enroll_buffer is not None:
            if _matches_any(lower, _DENY_WORDS, _DENY_PHRASES):
                self._enroll_buffer = None
                await self.rt.set_state("DORMANT")
                return
            await self._handle_enrollment_step()
            return

        # 1. Stop / Ruko / Band karo / Stop listening / Bye
        if lower in _STOP_WORDS or any(p in lower for p in _STOP_PHRASES if len(lower.split()) <= 12 or lower.startswith(p)):
            chk = await self._check_speaker()
            if chk.band == "stranger":
                if self.vault:
                    self.vault.record_audit(actor="stranger", event="stop_rejected", speaker_score=chk.score)
                await self.rt.set_state("DORMANT", label="Admin voice required", locked=True)
                return
            self.close_followup_window()
            await self.rt.interrupt("voice")
            return

        # 2. Voice confirmation / denial during an active Tier 2 CONFIRM gate
        pending = self.rt.gate.pending_ids
        if pending:
            is_confirm = _matches_any(lower, _CONFIRM_WORDS, _CONFIRM_PHRASES)
            is_deny = _matches_any(lower, _DENY_WORDS, _DENY_PHRASES)
            if is_confirm or is_deny:
                chk = await self._check_speaker()
                if is_confirm and chk.band not in {"admin", "unenrolled"}:
                    if self.vault:
                        self.vault.record_audit(
                            actor=chk.band, event="tier2_voice_confirm_blocked", speaker_score=chk.score
                        )
                    return
                self.rt.gate.resolve(pending[0], bool(is_confirm and not is_deny))
            return

        # 3. Hybrid Wake Gate: require "Hey Dot" when DORMANT and outside follow-up window
        woke, command = extract_wake_command(clean)
        if self.require_wake_when_dormant and not woke and not self.in_followup_window:
            log.info("ignoring ambient speech while DORMANT (no wake phrase): %r", clean)
            log_trace("voice_ignored_no_wake", raw=text, clean=clean, conf=confidence, state=self.rt.hud.state)
            return

        # Filter low-confidence follow-up whispers/noise so they never hijack an active task
        if not woke and confidence is not None and confidence < MIN_FOLLOWUP_CONFIDENCE:
            log.info("ignoring low-confidence follow-up (conf=%.3f): %r", confidence, clean)
            log_trace("voice_ignored_low_conf", raw=text, clean=clean, conf=confidence, state=self.rt.hud.state)
            return

        # 4. Deterministic Admin Speaker Biometric Gate
        chk = await self._check_speaker()
        log_trace(
            "voice_turn",
            raw=text,
            clean=clean,
            conf=confidence,
            woke=woke,
            in_followup=self.in_followup_window,
            speaker_band=chk.band,
            speaker_score=round(chk.score, 4),
        )
        if chk.band == "stranger":
            log.warning("SILENT SHIELD: blocked non-admin voice (score=%.3f): %r", chk.score, clean)
            if self.vault is not None:
                self.vault.record_audit(
                    actor="stranger", event="voice_rejected", speaker_score=chk.score, detail=clean
                )
            await self.rt.set_state("DORMANT", label="Admin voice required", locked=True)
            return

        goal = command if woke else clean

        if chk.band == "uncertain":
            log.info("uncertain speaker score=%.3f; requesting Touch ID or PIN", chk.score)
            self._pending_uncertain_goal = goal or None
            if self.vault is not None:
                self.vault.record_audit(
                    actor="uncertain", event="secondary_auth_prompted", speaker_score=chk.score, detail=clean
                )
            await self.rt.set_state(
                "INTERACT",
                label="Verify Admin",
                message="Voice unclear (background noise?). Tap Touch ID Unlock or enter Admin PIN.",
                choices=["Touch ID Unlock", "Cancel"],
                attention=True,
            )
            return

        if self.vault is not None and goal:
            self.vault.record_audit(actor=chk.band, event="voice_command", speaker_score=chk.score, detail=goal)

        if woke:
            play_earcon("wake", enabled=self._earcons_enabled())

        if woke and (not command or command.lower().strip() in _INCOMPLETE_VERBS):
            verb_prompt = f"{command.title()} what? Listening…" if command else "Listening…"
            await self.rt.set_state("LISTENING", label=verb_prompt[:48])
            self.open_followup_window(12.0)
            return

        if _ENROLL_RE.search(goal):
            await self._begin_voice_enrollment()
            return

        if _GUEST_ON_RE.search(goal) and chk.band in {"admin", "unenrolled"} and self.auth_gate is not None:
            self.auth_gate.grant_guest_window(10.0)
            await self.rt.set_state("INTERACT", label="Guest Mode (10m)", message="Temporary guest access enabled for 10 minutes (Tier 2 actions remain locked).")
            if self.rt.tts is not None:
                await self.rt.tts.speak("Guest mode's on for ten minutes.")
            return

        if _LOCK_RE.search(goal) and self.auth_gate is not None:
            self.auth_gate.revoke_guest_window()
            await self.rt.set_state("DORMANT", label="Admin Locked")
            if self.rt.tts is not None:
                await self.rt.tts.speak("Locked — only listening to you.")
            return

        if _DELETE_TEST_RE.search(goal):
            action = ActionSpec(
                kind="file.delete",
                target_label="Delete dot-demo.txt (dry-run)",
                args={"path": "~/Desktop/dot-demo.txt", "dry_run": True},
            )
            self._spawn(self.rt.router.execute(action))
            return

        # 7. Zero-latency deterministic local fast-path (avoids burning cloud quota on simple OS commands)
        fast = self._try_local_fast_action(goal)
        if fast is not None:
            self._spawn(self.rt.router.execute(fast))
            return

        if self.memory is not None:
            self.memory.observe_utterance(goal)
        self._start_goal(goal, input_source="voice")

    def _try_local_fast_action(self, goal: str) -> Optional[ActionSpec]:
        if _CLOSE_TAB_RE.match(goal):
            return ActionSpec(kind="key.press", target_label="Closing tab", args={"key": "w", "modifiers": ["cmd"]})
        if _NEW_TAB_RE.match(goal):
            return ActionSpec(kind="key.press", target_label="New tab", args={"key": "t", "modifiers": ["cmd"]})
        if _RELOAD_RE.match(goal):
            return ActionSpec(kind="key.press", target_label="Reloading page", args={"key": "r", "modifiers": ["cmd"]})
        if _BACK_RE.match(goal):
            return ActionSpec(kind="key.press", target_label="Going back", args={"key": "[", "modifiers": ["cmd"]})
        if _SCROLL_DOWN_RE.match(goal):
            return ActionSpec(kind="scroll", target_label="Scrolling down", args={"dy": -6})
        if _SCROLL_UP_RE.match(goal):
            return ActionSpec(kind="scroll", target_label="Scrolling up", args={"dy": 6})
        m_vol = _VOL_PCT_RE.search(goal)
        if m_vol:
            v = max(0, min(int(m_vol.group(1)), 100))
            return ActionSpec(kind="system.control", target_label=f"Volume {v}%", args={"command": "volume_set", "value": v})
        if _VOL_UP_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Volume up", args={"command": "volume_up"})
        if _VOL_DOWN_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Volume down", args={"command": "volume_down"})
        if _MUTE_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Muting audio", args={"command": "mute"})
        if _UNMUTE_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Unmuting audio", args={"command": "unmute"})
        if _MEDIA_PAUSE_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Play / Pause", args={"command": "play_pause"})
        if _NEXT_TRACK_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Next track", args={"command": "next_track"})
        if _PREV_TRACK_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Previous track", args={"command": "prev_track"})
        if _DARK_MODE_RE.match(goal):
            return ActionSpec(kind="system.control", target_label="Dark mode", args={"command": "dark_mode_toggle"})
        return None

    async def _run_scheduled_goal(self, goal: str, input_source: str, rec: TaskRecord) -> str:
        if rec.mode == "headless":
            bg_loop = AgentLoop(
                self.rt,
                self.agent.planner,
                memory=self.memory,
                playbooks=self.playbooks,
                blackboard=self.agent.blackboard,
                brain=self.agent.brain,
                headless=True,
                max_steps=self.agent.max_steps,
                step_settle_s=0.05,
                done_hold_s=0.05,
            )
            bg_loop.conversation_context = list(self.agent.conversation_context)
            outcome = await bg_loop.run_goal(goal, input_source=input_source)
            if len(bg_loop.conversation_context) > len(self.agent.conversation_context):
                self.agent.conversation_context.extend(
                    bg_loop.conversation_context[len(self.agent.conversation_context) :]
                )
                self.agent.conversation_context = self.agent.conversation_context[-12:]
            rec.detail = outcome
            return outcome
        outcome = await self.agent.run_goal(goal, input_source=input_source)
        rec.detail = outcome
        return outcome

    async def _on_scheduler_idle(self, outcome: str, _input_source: str) -> None:
        if outcome == "interact_open":
            self.open_followup_window(max(self.followup_window_s, 15.0))
        elif outcome in {"done", "cannot_complete", "max_steps"} and self.followup_window_s > 0:
            if self.rt.hud.state not in {"CONFIRM", "INTERACT"}:
                await self.rt.set_state("LISTENING", label="Listening…")
            self.open_followup_window(self.followup_window_s)
        elif self.rt.hud.state not in {"CONFIRM", "INTERACT"}:
            await self.rt.set_state("DORMANT")

    def _start_goal(self, goal: str, *, input_source: str) -> None:
        if self._followup_timer and not self._followup_timer.done():
            self._followup_timer.cancel()
        self.scheduler.submit(goal, input_source=input_source)
