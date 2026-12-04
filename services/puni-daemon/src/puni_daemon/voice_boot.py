"""Starts the real mic -> Silero -> STT pipeline (requires the `voice` extra)."""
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
    from .audio.vad import SileroProbability
    from .voice_router import VoiceIntentRouter

    engine = os.environ.get("PUNI_STT", "faster-whisper")
    model = os.environ.get("PUNI_STT_MODEL", "base.en")
    log.info("loading VAD + STT (%s/%s)…", engine, model)
    prob, stt = await asyncio.to_thread(lambda: (SileroProbability(), make_stt(engine, model)))
    log.info("VAD + STT ready; opening microphone")
    intent_router = VoiceIntentRouter(rt)
    pipeline = VoicePipeline(MicSource(), prob, stt, rt.barge_in, intent_router.on_transcript)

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
