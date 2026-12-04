"""Kokoro-82M streaming TTS with instant cancellation (barge-in)."""
from __future__ import annotations

import asyncio
import threading


class KokoroTTS:
    SAMPLE_RATE = 24_000

    def __init__(self, voice: str = "af_heart", lang_code: str = "a") -> None:
        from kokoro import KPipeline  # lazy: `voice` extra

        self._pipeline = KPipeline(lang_code=lang_code)
        self.voice = voice
        self._cancel = threading.Event()
        self._playing = False

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        self._cancel.set()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001 - stop is best-effort; cancel flag is authoritative
            pass

    def _run(self, text: str) -> None:
        import sounddevice as sd

        for _gs, _ps, audio in self._pipeline(text, voice=self.voice):
            if self._cancel.is_set():
                break
            sd.play(audio, self.SAMPLE_RATE)
            # Wait in small slices so cancel() takes effect within ~20 ms.
            while sd.get_stream().active:
                if self._cancel.wait(0.02):
                    sd.stop()
                    return

    async def speak(self, text: str) -> None:
        self._cancel.clear()
        self._playing = True
        try:
            await asyncio.to_thread(self._run, text)
        finally:
            self._playing = False
