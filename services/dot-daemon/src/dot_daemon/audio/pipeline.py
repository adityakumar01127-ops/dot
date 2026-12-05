"""capture -> Echo Gate -> VAD -> STT pipeline.

Stores `last_utterance_samples` so `AdminAuthGate` can verify the speaker's
256-d voiceprint on the exact captured waveform before any action runs.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Awaitable, Callable, Optional

from .barge_in import BargeInController
from .base import FRAME_MS, STT, AudioSource, SpeechProbability
from .vad import VadGate

log = logging.getLogger(__name__)

OnTranscript = Callable[[str, bool, Optional[float]], Awaitable[None]]

PRE_ROLL_FRAMES = 10  # 200 ms kept before speech_start so the first syllable isn't clipped
MAX_UTTERANCE_MS = 10_000
BARGE_IN_SPEAKER_RMS = 0.14  # while TTS plays, ignore speaker bleed below this RMS
ECHO_TAIL_S = 1.00


def _frame_rms(frame) -> float:
    """Fast RMS calculation: vectorized for numpy arrays, pure-Python fallback for lists."""
    n = len(frame)
    if n == 0:
        return 0.0
    if hasattr(frame, "dtype"):
        import numpy as np

        arr = np.asarray(frame, dtype=np.float32)
        return float(np.sqrt(np.mean(arr * arr)))
    return math.sqrt(sum(float(x) * float(x) for x in frame) / n)


def _concat_samples(frames: list) -> list[float]:
    """Flatten captured audio frames quickly (uses NumPy when frames are ndarrays)."""
    if not frames:
        return []
    if hasattr(frames[0], "dtype"):
        import numpy as np

        return np.concatenate([np.asarray(f, dtype=np.float32).ravel() for f in frames]).tolist()
    return [float(s) for f in frames for s in f]


class VoicePipeline:
    def __init__(self, source: AudioSource, prob: SpeechProbability, stt: STT,
                 barge_in: BargeInController, on_transcript: OnTranscript,
                 gate: Optional[VadGate] = None,
                 pre_stt_filter: Optional[Callable[[list[float]], bool]] = None) -> None:
        self.source = source
        self.prob = prob
        self.stt = stt
        self.barge_in = barge_in
        self.on_transcript = on_transcript
        self.gate = gate or VadGate()
        self.pre_stt_filter = pre_stt_filter
        self.last_utterance_samples: list[float] = []

    def _in_echo_suppression(self, frame) -> bool:
        tts = self.barge_in.tts
        if tts is None:
            return False
        tail = time.monotonic() - getattr(tts, "last_ended_monotonic", 0.0)
        if not tts.is_playing and tail > ECHO_TAIL_S:
            return False
        # Allow intentional loud user barge-in straight into the mic; suppress speaker bleed
        return _frame_rms(frame) < BARGE_IN_SPEAKER_RMS

    async def run(self) -> None:
        pre_roll: list = []
        utterance: list = []
        async for frame in self.source.frames():
            if self._in_echo_suppression(frame):
                if self.barge_in.tts is not None and self.barge_in.tts.is_playing:
                    # Only keep pre-roll while speaking; discard tail bleed after TTS ends
                    pre_roll.append(frame)
                    pre_roll = pre_roll[-PRE_ROLL_FRAMES:]
                else:
                    pre_roll.clear()
                if not self.gate.in_speech:
                    continue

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
        samples = _concat_samples(frames)
        if not samples:
            return
        self.last_utterance_samples = samples
        # Pre-STT Admin-Only Gate: reject YouTube/TV/stranger audio BEFORE burning Whisper GPU/CPU!
        if self.pre_stt_filter is not None:
            allowed = await asyncio.to_thread(self.pre_stt_filter, samples)
            if not allowed:
                if self.barge_in._get_state() == "LISTENING":
                    await self.barge_in._set_state("DORMANT")
                return
        t0 = time.monotonic()
        text, conf = await asyncio.to_thread(self.stt.transcribe, samples)
        dt_ms = int((time.monotonic() - t0) * 1000)
        log.info("stt(%s) %.2fs audio in %d ms -> %r (conf=%s)", getattr(self.stt, "name", "?"),
                 len(samples) / 16000.0, dt_ms, text, round(conf, 3) if conf is not None else None)
        if text:
            await self.on_transcript(text, True, conf)
        elif self.barge_in._get_state() == "LISTENING":
            await self.barge_in._set_state("DORMANT")
