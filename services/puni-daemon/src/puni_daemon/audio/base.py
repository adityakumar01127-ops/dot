"""Swappable audio interfaces. Real adapters import heavy deps lazily."""
from __future__ import annotations

from typing import AsyncIterator, Optional, Protocol, Sequence

SAMPLE_RATE = 16_000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 320

# A frame is a sequence of float32 samples in [-1, 1] (numpy array in practice).
Frame = Sequence[float]


class AudioSource(Protocol):
    def frames(self) -> AsyncIterator[Frame]: ...
    async def close(self) -> None: ...


class SpeechProbability(Protocol):
    """Returns speech probability in [0, 1] for one 20 ms frame (may buffer internally)."""

    def __call__(self, frame: Frame) -> Optional[float]: ...


class STT(Protocol):
    name: str

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        """Blocking; called from a worker thread. Returns (text, confidence)."""


class TTS(Protocol):
    @property
    def is_playing(self) -> bool: ...
    async def speak(self, text: str) -> None: ...
    def cancel(self) -> None: ...
