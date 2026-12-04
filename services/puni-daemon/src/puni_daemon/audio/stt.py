"""STT adapters. faster-whisper is the default; whisper.cpp via pywhispercpp is optional."""
from __future__ import annotations

import math
from typing import Optional, Sequence


class FasterWhisperSTT:
    name = "faster-whisper"

    def __init__(self, model: str = "base.en", compute_type: str = "int8") -> None:
        from faster_whisper import WhisperModel  # lazy: `voice` extra

        self._model = WhisperModel(model, device="cpu", compute_type=compute_type)

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        segments, _info = self._model.transcribe(
            audio, language="en", beam_size=1, vad_filter=False, condition_on_previous_text=False
        )
        segs = [s for s in segments if getattr(s, "no_speech_prob", 0.0) < 0.75]
        text = " ".join(s.text.strip() for s in segs).strip()
        if not segs:
            return text, None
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


def make_stt(engine: str = "faster-whisper", model: str = "base.en"):
    if engine == "whisper.cpp":
        return WhisperCppSTT(model)
    return FasterWhisperSTT(model)
