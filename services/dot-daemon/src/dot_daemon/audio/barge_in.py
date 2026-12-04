"""Barge-in: user speech while Dot is speaking halts everything immediately."""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Iterable, Optional

from .base import TTS

log = logging.getLogger(__name__)


class BargeInController:
    def __init__(self, tts: Optional[TTS], set_state: Callable[..., Awaitable[None]],
                 clear_os_queue: Callable[[], int], get_state: Callable[[], str],
                 *, wake_on_any_speech: bool = True,
                 cancel_silent_agent_on_vad: bool = True) -> None:
        self.tts = tts
        self._set_state = set_state
        self._clear_os_queue = clear_os_queue
        self._get_state = get_state
        self.wake_on_any_speech = wake_on_any_speech
        self.cancel_silent_agent_on_vad = cancel_silent_agent_on_vad
        self._llm_tasks: set[asyncio.Task] = set()

    def track_llm(self, task: asyncio.Task) -> asyncio.Task:
        self._llm_tasks.add(task)
        task.add_done_callback(self._llm_tasks.discard)
        return task

    @property
    def active_llm_tasks(self) -> Iterable[asyncio.Task]:
        return tuple(self._llm_tasks)

    def _halt(self) -> None:
        if self.tts is not None and self.tts.is_playing:
            self.tts.cancel()
        for t in list(self._llm_tasks):
            t.cancel()
        self._clear_os_queue()

    async def on_speech_start(self) -> bool:
        """Called on every VAD speech_start. Returns True if a barge-in occurred."""
        speaking = self.tts is not None and self.tts.is_playing
        if speaking:
            log.info("barge-in: halting active TTS (llm=%d)", len(self._llm_tasks))
            self._halt()
            await self._set_state("LISTENING")
            return True
        busy = bool(self._llm_tasks) or self._get_state() == "ACTING"
        if busy and self.cancel_silent_agent_on_vad:
            log.info("barge-in: speaking=False llm=%d", len(self._llm_tasks))
            self._halt()
            await self._set_state("LISTENING")
            return True
        if not busy and self.wake_on_any_speech and self._get_state() == "DORMANT":
            await self._set_state("LISTENING")
        return False
