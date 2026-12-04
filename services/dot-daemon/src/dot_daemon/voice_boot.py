"""Starts the full Admin-Locked Multilingual Dot Personal Agent runtime."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import sys

from .runtime import DotRuntime

log = logging.getLogger(__name__)


async def _passive_battery_watcher(rt: DotRuntime) -> None:
    """Gently nudges Admin once per discharge cycle if unplugged battery drops < 10%."""
    if sys.platform != "darwin" or os.environ.get("DOT_PASSIVE_ALERTS", "1") == "0":
        return
    alerted = False
    while True:
        await asyncio.sleep(120)
        try:
            out = await asyncio.to_thread(
                lambda: subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
            )
            if "AC Power" in out:
                alerted = False
                continue
            m = re.search(r"(\d+)%", out)
            if m and int(m.group(1)) < 10 and not alerted and rt.hud.state == "DORMANT":
                alerted = True
                pct = int(m.group(1))
                await rt.set_state(
                    "INTERACT",
                    label=f"Battery {pct}%",
                    message=f"Battery is critically low ({pct}%). Connect power so work isn't interrupted.",
                    attention=True,
                )
                if rt.tts is not None:
                    await rt.tts.speak(f"Battery is at {pct} percent.")
        except asyncio.CancelledError:
            return
        except Exception:
            pass


async def start_voice(rt: DotRuntime) -> asyncio.Task:
    from .audio.capture import MicSource
    from .audio.pipeline import VoicePipeline
    from .audio.stt import make_stt
    from .audio.tts import make_tts
    from .audio.vad import SileroProbability, VadGate
    from .security.memory import AdminBehaviorStore
    from .security.speaker_id import AdminAuthGate
    from .security.vault import AdminVault
    from .voice_router import VoiceIntentRouter

    if rt.tts is None:
        rt.tts = make_tts()
        rt.barge_in.tts = rt.tts

    vault = AdminVault()
    memory = AdminBehaviorStore(vault)
    auth_gate = AdminAuthGate(vault)

    # Share learned preferred_apps with MacOSAdapter
    if hasattr(rt.router.adapter, "preferred_apps"):
        rt.router.adapter.preferred_apps = vault.load().preferred_apps

    rt.barge_in.wake_on_any_speech = False
    # Never abort a silent running AgentLoop on unverified empty background noise;
    # TTS playback still barges in immediately on VAD onset.
    rt.barge_in.cancel_silent_agent_on_vad = False

    engine = os.environ.get("DOT_STT") or os.environ.get("PUNI_STT") or "auto"
    model = os.environ.get("DOT_STT_MODEL") or os.environ.get("PUNI_STT_MODEL") or "mlx-community/whisper-large-v3-turbo-q4"
    log.info(
        "loading VAD + multilingual STT (%s/%s) | voice_enrolled=%s…",
        engine, model, vault.is_voice_enrolled,
    )
    prob, stt = await asyncio.to_thread(lambda: (SileroProbability(), make_stt(engine, model)))
    log.info("VAD + STT (%s/%s) ready; opening microphone", getattr(stt, "name", engine), model)

    vad_gate = VadGate(start_threshold=0.45, end_threshold=0.28, hangover_ms=650, min_speech_ms=80)
    mic = MicSource()

    holder: dict[str, VoicePipeline] = {}
    intent_router = VoiceIntentRouter(
        rt,
        vault=vault,
        auth_gate=auth_gate,
        memory=memory,
        samples_provider=lambda: holder["pipe"].last_utterance_samples if "pipe" in holder else [],
        followup_window_s=10.0,
        require_wake_when_dormant=True,
    )
    pipeline = VoicePipeline(mic, prob, stt, rt.barge_in, intent_router.on_transcript, gate=vad_gate)
    holder["pipe"] = pipeline

    batt_task = asyncio.create_task(_passive_battery_watcher(rt))

    async def runner() -> None:
        try:
            await pipeline.run()
        except Exception as e:
            log.exception("voice pipeline stopped")
            label = getattr(e, "hud_label", "Voice error")
            rt.hud.force_dormant()
            rt.hud.snapshot.label = label[:48]
            await rt.broadcast(rt.snapshot_message())
        finally:
            batt_task.cancel()

    return asyncio.create_task(runner())
