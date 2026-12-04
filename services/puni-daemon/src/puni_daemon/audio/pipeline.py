"""capture -> VAD -> STT pipeline. Emits voice.transcript and drives barge-in."""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from .barge_in import BargeInController
from .base import FRAME_MS, STT, AudioSource, SpeechProbability
from .vad import VadGate

log = logging.getLogger(__name__)

OnTranscript = Callable[[str, bool, Optional[float]], Awaitable[None]]

PRE_ROLL_FRAMES = 10  # 200 ms kept before speech_start so the first syllable isn't clipped
MAX_UTTERANCE_MS = 15_000


class VoicePipeline:
    def __init__(self, source: AudioSource, prob: SpeechProbability, stt: STT,
                 barge_in: BargeInController, on_transcript: OnTranscript,
                 gate: Optional[VadGate] = None) -> None:
        self.source = source
        self.prob = prob
        self.stt = stt
        self.barge_in = barge_in
        self.on_transcript = on_transcript
        self.gate = gate or VadGate()

    async def run(self) -> None:
        pre_roll: list = []
        utterance: list = []
        async for frame in self.source.frames():
            p = self.prob(frame)
            event = self.gate.process(p) if p is not None else None
            if self.gate.in_speech or event == "speech_end":
                utterance.append(frame)
            else:
                pre_roll.append(frame)
                pre_roll = pre_roll[-PRE_ROLL_FRAMES:]

            if event == "speech_start":
                utterance = pre_roll + utterance
                pre_roll = []
                await self.barge_in.on_speech_start()
            too_long = len(utterance) * FRAME_MS >= MAX_UTTERANCE_MS
            if event == "speech_end" or (self.gate.in_speech and too_long):
                if too_long:
                    self.gate.reset()
                await self._finish(utterance)
                utterance = []

    async def _finish(self, frames: list) -> None:
        samples = [s for f in frames for s in f]
        if not samples:
            return
        text, conf = await asyncio.to_thread(self.stt.transcribe, samples)
        if text:
            await self.on_transcript(text, True, conf)
        elif self.barge_in._get_state() == "LISTENING":
            await self.barge_in._set_state("DORMANT")
