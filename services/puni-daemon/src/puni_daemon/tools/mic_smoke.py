"""Live microphone + Silero VAD smoke test (2.5 s capture at 16 kHz / 20 ms frames).

    uv run python -m puni_daemon.tools.mic_smoke
"""
from __future__ import annotations

import asyncio
import math
import sys

from ..audio.base import FRAME_SAMPLES, SAMPLE_RATE
from ..audio.capture import MicSource
from ..audio.vad import SileroProbability, VadGate
from ..errors import PermissionMissing


async def run_smoke(duration_s: float = 2.5) -> int:
    import sounddevice as sd

    try:
        dev = sd.query_devices(kind="input")
        print(f"input device: {dev['name']} (default sr={dev['default_samplerate']})")
    except Exception as e:
        print(f"no input device available: {e}", file=sys.stderr)
        return 1

    prob = SileroProbability()
    gate = VadGate()
    src = MicSource()
    target_frames = int(duration_s * 1000 // 20)
    count = 0
    peak_rms = 0.0
    peak_vad = 0.0
    events: list[tuple[int, str]] = []

    try:
        async for frame in src.frames():
            assert len(frame) == FRAME_SAMPLES, f"expected {FRAME_SAMPLES} samples, got {len(frame)}"
            rms = math.sqrt(sum(float(x) * float(x) for x in frame) / len(frame))
            peak_rms = max(peak_rms, rms)
            p = prob(frame)
            if p is not None:
                peak_vad = max(peak_vad, p)
                ev = gate.process(p)
                if ev:
                    events.append((count * 20, ev))
            count += 1
            if count >= target_frames:
                break
    except PermissionMissing as e:
        print(f"PERMISSION REQUIRED: {e}", file=sys.stderr)
        return 2
    finally:
        await src.close()

    print(
        f"captured {count} frames ({count * 20} ms @ {SAMPLE_RATE} Hz) | "
        f"peak_rms={peak_rms:.5f} | peak_vad_prob={peak_vad:.3f} | events={events}"
    )
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(run_smoke()))


if __name__ == "__main__":
    main()
