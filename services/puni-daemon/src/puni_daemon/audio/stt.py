"""Multilingual STT adapters (`large-v3-turbo` auto-detecting Hindi, Hinglish, English & more)."""
from __future__ import annotations

import math
from typing import Optional, Sequence

_INITIAL_PROMPT = (
    "Hey Puni, open YouTube, Spotify, Apple Music, Photos, Safari, Finder, Calculator. "
    "YouTube kholo, Photos kholo, pehli photo select karo, share karo, "
    "haan confirm, nahi cancel, ruk jao, band karo."
)


class FasterWhisperSTT:
    name = "faster-whisper"

    def __init__(self, model: str = "large-v3-turbo", compute_type: str = "int8",
                 language: Optional[str] = None) -> None:
        from faster_whisper import WhisperModel  # lazy: `voice` extra

        self._model = WhisperModel(model, device="cpu", compute_type=compute_type)
        # None = automatic multilingual + Hinglish code-switching detection
        self.language = language

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        if len(audio) == 0:
            return "", None
        rms = float(np.sqrt(np.mean(audio * audio)))
        if rms < 0.0020:
            return "", None

        segments, _info = self._model.transcribe(
            audio,
            language=self.language,
            task="transcribe",
            beam_size=5,
            best_of=3,
            temperature=0.0,
            vad_filter=False,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            initial_prompt=_INITIAL_PROMPT,
        )
        segs = [s for s in segments if getattr(s, "no_speech_prob", 0.0) < 0.72]
        text = " ".join(s.text.strip() for s in segs).strip()
        if not segs or not text:
            return "", None
        avg_logprob = sum(s.avg_logprob for s in segs) / len(segs)
        return text, max(0.0, min(1.0, math.exp(avg_logprob)))


class WhisperCppSTT:
    name = "whisper.cpp"

    def __init__(self, model: str = "base.en") -> None:
        from pywhispercpp.model import Model  # lazy: `whispercpp` extra

        self._model = Model(model, print_realtime=False, print_progress=False)

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        segs = self._model.transcribe(np.asarray(samples, dtype=np.float32))
        return " ".join(s.text.strip() for s in segs).strip(), None


def make_stt(engine: str = "faster-whisper", model: str = "large-v3-turbo"):
    if engine == "whisper.cpp":
        return WhisperCppSTT(model)
    return FasterWhisperSTT(model)
