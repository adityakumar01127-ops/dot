"""Bilingual English + Hindi TTS (`Rishi`/`Lekha` instant macOS voices & `Kokoro-82M`)
with instant barge-in cancellation and playback echo guard timestamps.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import threading
import time
from typing import Optional

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def is_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI_RE.search(text))


class MacOSSayTTS:
    """Zero-latency offline bilingual TTS using macOS `Rishi` (en_IN) and `Lekha` (hi_IN)."""

    def __init__(self, en_voice: str = "Rishi", hi_voice: str = "Lekha", rate: int = 195) -> None:
        self.en_voice = en_voice
        self.hi_voice = hi_voice
        self.rate = rate
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._playing = False
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
        self._playing = False
        self.last_ended_monotonic = time.monotonic()

    async def speak(self, text: str) -> None:
        clean = text.strip()
        if not clean or sys.platform != "darwin":
            return
        self.last_spoken_text = clean
        voice = self.hi_voice if is_devanagari(clean) else self.en_voice
        self._playing = True
        try:
            def _run() -> None:
                with self._lock:
                    p = subprocess.Popen(
                        ["/usr/bin/say", "-v", voice, "-r", str(self.rate), clean],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._proc = p
                p.wait()

            await asyncio.to_thread(_run)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()


class KokoroTTS:
    """Kokoro-82M neural streaming TTS supporting English (`a`) and Hindi (`h`)."""

    SAMPLE_RATE = 24_000

    def __init__(self, en_voice: str = "af_heart", hi_voice: str = "hf_alpha") -> None:
        from kokoro import KPipeline  # lazy: `voice` extra

        self._en_pipe = KPipeline(lang_code="a")
        self._hi_pipe: Optional[KPipeline] = None
        self._KPipeline = KPipeline
        self.en_voice = en_voice
        self.hi_voice = hi_voice
        self._cancel = threading.Event()
        self._playing = False
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        self._cancel.set()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001
            pass
        self._playing = False
        self.last_ended_monotonic = time.monotonic()

    def _run(self, text: str) -> None:
        import sounddevice as sd

        if is_devanagari(text):
            if self._hi_pipe is None:
                self._hi_pipe = self._KPipeline(lang_code="h")
            pipe, voice = self._hi_pipe, self.hi_voice
        else:
            pipe, voice = self._en_pipe, self.en_voice

        for _gs, _ps, audio in pipe(text, voice=voice):
            if self._cancel.is_set():
                break
            sd.play(audio, self.SAMPLE_RATE)
            while sd.get_stream().active:
                if self._cancel.wait(0.02):
                    sd.stop()
                    return

    async def speak(self, text: str) -> None:
        self._cancel.clear()
        self.last_spoken_text = text.strip()
        self._playing = True
        try:
            await asyncio.to_thread(self._run, text)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()


def make_tts():
    engine = (os.environ.get("DOT_TTS") or os.environ.get("PUNI_TTS") or "macos").strip().lower()
    persona = (os.environ.get("DOT_VOICE_STYLE") or os.environ.get("PUNI_VOICE_STYLE") or "in").strip().lower()
    if engine == "kokoro":
        return KokoroTTS()
    en_voice = "Rishi" if persona == "in" else "Samantha"
    return MacOSSayTTS(en_voice=en_voice, hi_voice="Lekha")
