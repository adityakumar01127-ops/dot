"""Subtle 40ms pure-NumPy non-intrusive audio earcons (`wake`, `done`, `confirm`).

Synthesizes gentle sine-envelope chirps at amplitude 0.08 so the Admin gets instant
tactile feedback without watching the edge dot. Automatically no-ops during pytest
or when `earcons_enabled` is turned off in Dot Studio.
"""
from __future__ import annotations

import os
import threading
from typing import Literal

import numpy as np

EarconKind = Literal["wake", "done", "confirm"]


def generate_earcon_samples(kind: EarconKind, sample_rate: int = 24_000) -> np.ndarray:
    """Synthesize a ~40-65ms Hann-enveloped sine chirp in float32 [-0.1, 0.1]."""
    if kind == "wake":
        # Crisp rising chirp 520 Hz -> 780 Hz (40 ms)
        dur = 0.040
        n = max(16, int(sample_rate * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        freqs = np.linspace(520.0, 780.0, n, dtype=np.float32)
        phase = 2.0 * np.pi * np.cumsum(freqs) / float(sample_rate)
        wave = np.sin(phase)
    elif kind == "done":
        # Warm two-tone fifth 660 Hz -> 990 Hz (52 ms)
        dur = 0.052
        n = max(16, int(sample_rate * dur))
        half = n // 2
        t1 = np.arange(half, dtype=np.float32) / float(sample_rate)
        t2 = np.arange(n - half, dtype=np.float32) / float(sample_rate)
        wave = np.concatenate([
            np.sin(2.0 * np.pi * 660.0 * t1),
            np.sin(2.0 * np.pi * 990.0 * t2),
        ])
    else:  # "confirm"
        # Gentle double-pulse attention chime at 587 Hz (60 ms)
        dur = 0.060
        n = max(16, int(sample_rate * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        pulse = 0.5 * (1.0 - np.cos(4.0 * np.pi * t / dur))
        wave = np.sin(2.0 * np.pi * 587.0 * t) * pulse

    env = np.hanning(len(wave)).astype(np.float32)
    return (wave * env * 0.08).astype(np.float32)


def play_earcon(kind: EarconKind, enabled: bool = True) -> bool:
    """Fire-and-forget earcon playback on a daemon thread. Returns True if dispatched."""
    if not enabled:
        return False
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("DOT_EARCONS") == "0":
        return False

    samples = generate_earcon_samples(kind)

    def _worker() -> None:
        try:
            import sounddevice as sd

            sd.play(samples, samplerate=24_000, blocking=True)
        except Exception:
            pass

    threading.Thread(target=_worker, name=f"dot-earcon-{kind}", daemon=True).start()
    return True
