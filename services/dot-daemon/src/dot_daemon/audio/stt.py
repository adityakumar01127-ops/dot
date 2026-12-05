"""Multilingual STT adapters:
1. `MlxWhisperSTT` (Apple Silicon M-series Metal GPU — sub-second Hindi/Hinglish/English)
2. `FasterWhisperSTT` (CPU/CUDA cross-platform fallback)
3. `WhisperCppSTT` (optional `whispercpp` extra)

Includes repetition-loop collapsing and phantom-silence hallucination filtering.
"""
from __future__ import annotations

import logging
import math
import platform
import re
import sys
from typing import Optional, Sequence

log = logging.getLogger(__name__)

_INITIAL_PROMPT = (
    "Hey Dot, open YouTube, Spotify, Apple Music, Photos, Safari, Finder, Calculator. "
    "YouTube kholo, Photos kholo, pehli photo select karo, share karo, AirDrop karo, "
    "haan confirm, nahi cancel, ruk jao, band karo."
)

_PHANTOM_SILENCE_RE = re.compile(
    r"^(?:thank\s+you(?:\s+so\s+much|\s+very\s+much)?|thanks(?:\s+for\s+watching)?|"
    r"bye(?:\s+bye)?|see\s+you(?:\s+next\s+time)?|you|oh+|yeah+|hey+)$",
    re.IGNORECASE,
)


def clean_whisper_output(text: str, confidence: Optional[float], duration_s: float) -> str:
    """Filter classic Whisper silence hallucinations and collapse repetition loops."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    words = cleaned.split()
    if len(words) >= 8 and len({w.lower().strip(".,!?") for w in words}) <= 2:
        return ""
    # Collapse mild repeated comma clauses while preserving real leading command
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    # Filter low-confidence Whisper multi-word phrase loops (e.g. "foo bar baz, foo bar baz")
    if (
        len(parts) >= 2
        and parts[-1].lower().strip(".!?") == parts[-2].lower().strip(".!?")
        and len(parts[-1].split()) >= 3
        and (confidence is None or confidence < 0.60)
    ):
        return ""
    if len(parts) >= 4 and len(set(p.lower() for p in parts[-4:])) <= 2:
        dedup: list[str] = []
        for p in parts:
            if not dedup or dedup[-1].lower() != p.lower():
                dedup.append(p)
        cleaned = ", ".join(dedup)
    stripped = cleaned.strip(".,!? ")
    if _PHANTOM_SILENCE_RE.match(stripped) and (confidence is None or confidence < 0.55) and duration_s < 2.8:
        return ""
    return cleaned


class MlxWhisperSTT:
    """Apple Silicon Metal-accelerated multilingual Whisper."""

    name = "mlx-whisper"

    def __init__(self, repo: str = "mlx-community/whisper-large-v3-turbo-q4", language: Optional[str] = None) -> None:
        import mlx_whisper  # noqa: F401 - lazy verify Metal package
        import numpy as np

        self._mlx_whisper = mlx_whisper
        self.repo = repo
        self.language = language
        # Pre-warm Metal shaders once during daemon startup so the first voice turn is <0.5s
        self._mlx_whisper.transcribe(
            np.zeros(4000, dtype=np.float32),
            path_or_hf_repo=self.repo,
            condition_on_previous_text=False,
        )

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        if len(audio) == 0:
            return "", None
        rms = float(np.sqrt(np.mean(audio * audio)))
        if rms < 0.0022:
            return "", None

        res = self._mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.repo,
            language=self.language,
            task="transcribe",
            temperature=0.0,
            compression_ratio_threshold=2.2,
            no_speech_threshold=0.58,
            condition_on_previous_text=False,
            initial_prompt=_INITIAL_PROMPT,
        )
        segs = res.get("segments") or []
        valid = [
            s for s in segs
            if s.get("no_speech_prob", 0.0) < 0.68 and s.get("compression_ratio", 1.0) < 2.3
        ]
        raw_text = " ".join(s.get("text", "").strip() for s in valid).strip() if valid else ""
        conf: Optional[float] = None
        if valid:
            avg_lp = sum(float(s.get("avg_logprob", -1.0)) for s in valid) / len(valid)
            conf = max(0.0, min(1.0, math.exp(avg_lp)))
        cleaned = clean_whisper_output(raw_text, conf, len(audio) / 16_000.0)
        if not cleaned:
            return "", None
        return cleaned, conf


class FasterWhisperSTT:
    name = "faster-whisper"

    def __init__(self, model: str = "small", compute_type: str = "int8",
                 language: Optional[str] = None) -> None:
        from faster_whisper import WhisperModel  # lazy: `voice` extra

        self._model = WhisperModel(model, device="cpu", compute_type=compute_type, cpu_threads=4)
        self.language = language

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        audio = np.asarray(samples, dtype=np.float32)
        if len(audio) == 0:
            return "", None
        rms = float(np.sqrt(np.mean(audio * audio)))
        if rms < 0.0022:
            return "", None

        segments, _info = self._model.transcribe(
            audio,
            language=self.language,
            task="transcribe",
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=True,
            repetition_penalty=1.25,
            no_repeat_ngram_size=3,
            compression_ratio_threshold=2.2,
            condition_on_previous_text=False,
            no_speech_threshold=0.58,
            initial_prompt=_INITIAL_PROMPT,
        )
        segs = [
            s for s in segments
            if getattr(s, "no_speech_prob", 0.0) < 0.68 and getattr(s, "compression_ratio", 1.0) < 2.3
        ]
        raw_text = " ".join(s.text.strip() for s in segs).strip()
        if not segs or not raw_text:
            return "", None
        avg_logprob = sum(s.avg_logprob for s in segs) / len(segs)
        conf = max(0.0, min(1.0, math.exp(avg_logprob)))
        cleaned = clean_whisper_output(raw_text, conf, len(audio) / 16_000.0)
        if not cleaned:
            return "", None
        return cleaned, conf


class WhisperCppSTT:
    name = "whisper.cpp"

    def __init__(self, model: str = "base.en") -> None:
        from pywhispercpp.model import Model  # lazy: `whispercpp` extra

        self._model = Model(model, print_realtime=False, print_progress=False)

    def transcribe(self, samples: Sequence[float]) -> tuple[str, Optional[float]]:
        import numpy as np

        segs = self._model.transcribe(np.asarray(samples, dtype=np.float32))
        return " ".join(s.text.strip() for s in segs).strip(), None


def make_stt(engine: str = "auto", model: str = "mlx-community/whisper-large-v3-turbo-q4"):
    eng = engine.strip().lower()
    if eng == "whisper.cpp":
        return WhisperCppSTT(model)
    if eng == "auto" and sys.platform == "darwin" and platform.machine() == "arm64":
        try:
            import mlx_whisper  # noqa: F401

            repo = model if "/" in model else "mlx-community/whisper-large-v3-turbo-q4"
            return MlxWhisperSTT(repo)
        except ImportError:
            log.info("mlx-whisper unavailable; falling back to faster-whisper")
    if eng == "mlx-whisper":
        repo = model if "/" in model else "mlx-community/whisper-large-v3-turbo-q4"
        return MlxWhisperSTT(repo)
    fw_model = "small" if "/" in model else model
    return FasterWhisperSTT(fw_model)
