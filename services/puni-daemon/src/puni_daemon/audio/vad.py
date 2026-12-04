"""VAD hysteresis gate + Silero adapter.

``VadGate`` is pure Python and fully unit-tested: it turns per-frame speech
probabilities into ``speech_start`` / ``speech_end`` events using a start
threshold (0.3) and a silence hangover (500 ms).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from .base import FRAME_MS, FRAME_SAMPLES, Frame

VadEvent = Literal["speech_start", "speech_end"]


@dataclass
class VadGate:
    start_threshold: float = 0.3
    end_threshold: float = 0.15
    hangover_ms: int = 500
    frame_ms: int = FRAME_MS
    min_speech_ms: int = 0
    in_speech: bool = field(default=False, init=False)
    _silence_ms: int = field(default=0, init=False)
    _onset_ms: int = field(default=0, init=False)

    def process(self, prob: float) -> Optional[VadEvent]:
        if not self.in_speech:
            if prob >= self.start_threshold:
                self._onset_ms += self.frame_ms
                if self._onset_ms >= max(self.frame_ms, self.min_speech_ms):
                    self.in_speech = True
                    self._silence_ms = 0
                    self._onset_ms = 0
                    return "speech_start"
            else:
                self._onset_ms = 0
            return None
        if prob < self.end_threshold:
            self._silence_ms += self.frame_ms
            if self._silence_ms >= self.hangover_ms:
                self.in_speech = False
                self._silence_ms = 0
                return "speech_end"
        else:
            self._silence_ms = 0
        return None

    def reset(self) -> None:
        self.in_speech = False
        self._silence_ms = 0
        self._onset_ms = 0


class SileroProbability:
    """Silero VAD v5 needs 512-sample windows at 16 kHz; we buffer 20 ms frames.

    Returns the latest probability for each incoming frame (None until the first window).
    """

    WINDOW = 512

    def __init__(self) -> None:
        import numpy as np  # lazy: `voice` extra
        import torch
        from silero_vad import load_silero_vad

        self._np = np
        self._torch = torch
        self._model = load_silero_vad()
        self._buf = np.zeros(0, dtype=np.float32)
        self._last: Optional[float] = None

    def __call__(self, frame: Frame) -> Optional[float]:
        np = self._np
        self._buf = np.concatenate([self._buf, np.asarray(frame, dtype=np.float32)])
        while len(self._buf) >= self.WINDOW:
            window, self._buf = self._buf[: self.WINDOW], self._buf[self.WINDOW:]
            self._last = float(self._model(self._torch.from_numpy(window), 16_000).item())
        return self._last


assert FRAME_SAMPLES == 320
