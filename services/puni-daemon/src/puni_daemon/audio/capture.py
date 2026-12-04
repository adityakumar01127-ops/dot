"""Microphone capture: 16 kHz mono float32, 20 ms (320-sample) frames. Audio never leaves the device."""
from __future__ import annotations

import asyncio
from typing import AsyncIterator

from ..errors import PermissionMissing
from .base import FRAME_SAMPLES, SAMPLE_RATE, Frame


class MicSource:
    def __init__(self, device: int | str | None = None) -> None:
        self.device = device
        self._stream = None
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=200)

    async def _open(self) -> None:
        try:
            import sounddevice as sd  # lazy: `voice` extra
        except ImportError as e:
            raise RuntimeError("sounddevice not installed: run `uv sync --extra voice`") from e
        loop = asyncio.get_running_loop()

        def callback(indata, frames, time_info, status):  # audio thread
            chunk = indata[:, 0].copy()
            loop.call_soon_threadsafe(self._push, chunk)

        try:
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                          blocksize=FRAME_SAMPLES, device=self.device, callback=callback)
            self._stream.start()
        except sd.PortAudioError as e:
            raise PermissionMissing("microphone", str(e)) from e

    def _push(self, chunk) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # drop oldest rather than grow latency
        self._queue.put_nowait(chunk)

    async def frames(self) -> AsyncIterator[Frame]:
        if self._stream is None:
            await self._open()
        while True:
            yield await self._queue.get()

    async def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
