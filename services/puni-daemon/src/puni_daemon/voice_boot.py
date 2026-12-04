"""Starts the real mic -> Silero -> STT -> Multimodal Agent pipeline."""
from __future__ import annotations

import asyncio
import logging
import os

from .runtime import PuniRuntime

log = logging.getLogger(__name__)


async def start_voice(rt: PuniRuntime) -> asyncio.Task:
    from .audio.capture import MicSource
    from .audio.pipeline import VoicePipeline
    from .audio.stt import make_stt
    from .audio.vad import SileroProbability, VadGate
    from .voice_router import VoiceIntentRouter

    # Do not flicker the HUD on random ambient room noise when DORMANT;
    # wake phrase ("Hey Puni"), dot-click, or active 10s follow-up opens LISTENING.
    rt.barge_in.wake_on_any_speech = False

    engine = os.environ.get("PUNI_STT", "faster-whisper")
    model = os.environ.get("PUNI_STT_MODEL", "large-v3-turbo")
    log.info("loading VAD + STT (%s/%s)…", engine, model)
    prob, stt = await asyncio.to_thread(lambda: (SileroProbability(), make_stt(engine, model)))
    log.info("VAD + STT (%s/%s) ready; opening microphone", engine, model)

    intent_router = VoiceIntentRouter(rt, followup_window_s=10.0, require_wake_when_dormant=True)
    # 750 ms hangover prevents mid-sentence breath pauses ("Open YouTube ... and search Godzilla") from splitting
    vad_gate = VadGate(start_threshold=0.35, end_threshold=0.18, hangover_ms=750)
    pipeline = VoicePipeline(MicSource(), prob, stt, rt.barge_in, intent_router.on_transcript, gate=vad_gate)

    async def runner() -> None:
        try:
            await pipeline.run()
        except Exception as e:  # surfaced to HUD + log, never swallowed
            log.exception("voice pipeline stopped")
            label = getattr(e, "hud_label", "Voice error")
            rt.hud.force_dormant()
            rt.hud.snapshot.label = label[:48]
            await rt.broadcast(rt.snapshot_message())

    return asyncio.create_task(runner())
