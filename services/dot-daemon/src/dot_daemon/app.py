"""FastAPI app factory: /ws/hud (JSON-RPC over WebSocket) and /healthz."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import __version__
from .blackboard import GLOBAL_BLACKBOARD, BlackboardStore
from .os_control.browser_bridge import BROWSER_HUB
from .runtime import DotRuntime
from .scheduler import ExecutionMode, TaskRecord, TaskScheduler
from .security.playbooks import PlaybookStore
from .trace import TRACE_PATH

log = logging.getLogger(__name__)

ALLOWED_ORIGINS = {None, "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                   "http://localhost:1420", "http://127.0.0.1:1420"}
ALLOWED_BROWSER_EXT_PREFIXES = ("chrome-extension://", "moz-extension://", "safari-web-extension://")


class EnrollCaptureRequest(BaseModel):
    name: str = "Primary Admin"
    duration_s: float = 3.2
    reset: bool = False


class PreferencesUpdateRequest(BaseModel):
    earcons_enabled: bool = True


class TaskSubmitRequest(BaseModel):
    goal: str
    mode: Optional[ExecutionMode] = None


class ProfileUpdateRequest(BaseModel):
    facts: dict[str, str]


class WatchdogCreateRequest(BaseModel):
    goal: str
    label: Optional[str] = None
    interval_minutes: Optional[int] = None
    kind: Optional[str] = None
    target: Optional[str] = None
    condition_op: Optional[str] = None
    threshold: Optional[float] = None
    match_text: Optional[str] = None


class VoiceSettingsRequest(BaseModel):
    voice_persona: str = "gemini_kore"


class VoiceTestRequest(BaseModel):
    voice_persona: Optional[str] = None
    text: Optional[str] = None


def create_app(runtime: Optional[DotRuntime] = None, voice: bool = False, debug: bool = False) -> FastAPI:
    rt = runtime or DotRuntime()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if voice:
            from .voice_boot import start_voice

            task = await start_voice(rt)
        wd_task = None
        # Skip auto-opening ~/.dot/vault.enc inside sandboxed TestClient tests unless test provides rt._vault
        if not os.environ.get("PYTEST_CURRENT_TEST") or getattr(rt, "_vault", None) is not None:
            wd_mgr = _get_watchdog_manager()
            _sync_adapter_refs()
            wd_task = asyncio.create_task(wd_mgr.run_forever(), name="dot-watchdog-loop")
        try:
            yield
        finally:
            if wd_task is not None:
                wd_task.cancel()
            if task is not None:
                task.cancel()

    app = FastAPI(title="dot-daemon", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o for o in ALLOWED_ORIGINS if o is not None],
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
    )
    app.state.runtime = rt

    enroll_sessions: dict[str, list[list[float]]] = {}

    def _get_vault():
        v = getattr(rt, "_vault", None)
        if v is None:
            from .security.vault import AdminVault

            v = AdminVault()
            rt._vault = v  # type: ignore[attr-defined]
        return v

    def _get_auth_gate():
        g = getattr(rt, "_auth_gate", None)
        if g is None:
            from .security.speaker_id import AdminAuthGate

            g = AdminAuthGate(_get_vault())
            rt._auth_gate = g  # type: ignore[attr-defined]
        return g

    def _get_blackboard() -> BlackboardStore:
        bb = getattr(rt, "_blackboard", None)
        return bb if isinstance(bb, BlackboardStore) else GLOBAL_BLACKBOARD

    def _get_brain():
        from .brain import BrainCortex, get_global_brain

        br = getattr(rt, "_brain", None)
        return br if isinstance(br, BrainCortex) else get_global_brain()

    def _get_scheduler() -> TaskScheduler:
        sched = getattr(rt, "_scheduler", None)
        if isinstance(sched, TaskScheduler):
            return sched

        async def _standalone_runner(goal: str, input_source: str, rec: TaskRecord) -> str:
            from .planner.agent import AgentLoop
            from .planner.providers import make_planner
            from .security.memory import AdminBehaviorStore

            mem = None
            pb = None
            try:
                v = _get_vault()
                mem = AdminBehaviorStore(v)
                if input_source in {"typed", "text", "studio"}:
                    mem.observe_utterance(goal)
                pb = PlaybookStore(v)
            except Exception:
                pass
            loop = AgentLoop(
                rt,
                make_planner(),
                memory=mem,
                playbooks=pb,
                blackboard=_get_blackboard(),
                brain=_get_brain(),
                headless=(rec.mode == "headless"),
                step_settle_s=0.05 if rec.mode == "headless" else 0.25,
                done_hold_s=0.05 if rec.mode == "headless" else 0.35,
            )
            out = await loop.run_goal(goal, input_source=input_source)
            rec.detail = out
            return out

        sched = TaskScheduler(_standalone_runner)
        rt._scheduler = sched  # type: ignore[attr-defined]
        rt.on_interrupt = lambda reason: sched.cancel_all(reason)
        return sched

    def _get_watchdog_manager():
        from .watchdog import WatchdogManager

        mgr = getattr(rt, "_watchdog_manager", None)
        if isinstance(mgr, WatchdogManager):
            return mgr
        mgr = WatchdogManager(_get_vault(), _get_scheduler(), runtime=rt, blackboard=_get_blackboard())
        rt._watchdog_manager = mgr  # type: ignore[attr-defined]
        return mgr

    def _sync_adapter_refs() -> None:
        adp = getattr(rt.router, "adapter", None)
        if adp is not None:
            try:
                adp._vault = _get_vault()
                adp._watchdog_manager = _get_watchdog_manager()
                adp._blackboard = _get_blackboard()
            except Exception:
                pass

    @app.get("/health")
    @app.get("/healthz")
    async def healthz() -> dict:
        try:
            perms = rt.router.adapter.permissions()
        except Exception as e:  # noqa: BLE001 - reported, not swallowed
            perms = {"error": str(e)}
        return {"ok": True, "version": __version__, "state": rt.hud.state,
                "adapter": rt.router.adapter.name, "permissions": perms, "clients": len(rt.clients)}

    @app.get("/status")
    async def status() -> dict:
        try:
            perms = rt.router.adapter.permissions()
        except Exception as e:  # noqa: BLE001
            perms = {"error": str(e)}
        voice_enrolled = False
        admins: list[dict[str, Any]] = []
        earcons_enabled = True
        voice_persona = "gemini_kore"
        playbook_count = 0
        personal_fact_count = 0
        try:
            v = _get_vault()
            admins = v.list_admins_public()
            voice_enrolled = len(admins) > 0
            vd = v.load()
            earcons_enabled = bool(vd.earcons_enabled)
            voice_persona = str(vd.voice_persona or "neerja_in")
            playbook_count = len(vd.playbooks)
            personal_fact_count = len(vd.personal_facts)
        except Exception:
            pass
        sched = _get_scheduler()
        bb = _get_blackboard()
        brain_summary = _get_brain().summary_public(limit=4)
        recent_events: list[dict] = []
        try:
            if TRACE_PATH.exists():
                lines = TRACE_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()[-15:]
                for ln in reversed(lines):
                    if ln.strip():
                        recent_events.append(json.loads(ln))
        except Exception:
            pass
        return {
            "ok": True,
            "version": __version__,
            "state": rt.hud.state,
            "adapter": rt.router.adapter.name,
            "permissions": perms,
            "clients": len(rt.clients),
            "voice_enrolled": voice_enrolled,
            "admin_count": len(admins),
            "admins": admins,
            "earcons_enabled": earcons_enabled,
            "voice_persona": voice_persona,
            "playbook_count": playbook_count,
            "personal_fact_count": personal_fact_count,
            "active_tasks": sched.active_count,
            "blackboard_count": len(bb.list_public()),
            "brain_episode_count": brain_summary["episode_count"],
            "brain_lesson_count": brain_summary["lesson_count"],
            "brain_strategy_count": brain_summary["strategy_count"],
            "browser_ext_connected": BROWSER_HUB.has_connected_extension,
            "stt_model": os.environ.get("DOT_STT_MODEL", "mlx-community/whisper-large-v3-turbo-q4"),
            "recent_events": recent_events,
        }

    _ENROLL_PHRASES = [
        "My voice unlocks this device for secure hands-free work.",
        "Mera device sirf meri aawaz se chalna chahiye.",
        "Confirm my identity so background videos are always ignored.",
    ]

    @app.get("/voice/admins")
    async def list_voice_admins() -> dict:
        v = _get_vault()
        admins = v.list_admins_public()
        return {"enrolled": len(admins) > 0, "admins": admins, "prompts": _ENROLL_PHRASES}

    @app.post("/voice/enroll/capture")
    async def capture_enrollment_phrase(req: EnrollCaptureRequest) -> dict:
        clean_name = req.name.strip()[:40] or "Primary Admin"
        if req.reset:
            enroll_sessions.pop(clean_name, None)

        dur = max(1.5, min(float(req.duration_s), 5.0))

        def _record_and_embed() -> tuple[list[float], float]:
            import sounddevice as sd

            sr = 16_000
            frames = int(dur * sr)
            rec = sd.rec(frames, samplerate=sr, channels=1, dtype="float32")
            sd.wait()
            samples = rec.reshape(-1).tolist()
            rms = math.sqrt(sum(x * x for x in samples) / max(1, len(samples)))
            if rms < 0.004:
                raise ValueError("Audio too quiet — please speak clearly near your microphone.")
            emb = _get_auth_gate().extract_embedding(samples)
            return emb, rms

        # Suppress normal wake/command routing while capturing an enrollment phrase (+2s tail)
        import time as _time

        rt._enroll_mute_until = _time.monotonic() + dur + 2.5  # type: ignore[attr-defined]
        try:
            emb, rms = await asyncio.to_thread(_record_and_embed)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Voice capture failed: {e}") from e
        finally:
            rt._enroll_mute_until = _time.monotonic() + 1.5  # type: ignore[attr-defined]

        buf = enroll_sessions.setdefault(clean_name, [])
        buf.append(emb)
        step = len(buf)
        if step < 3:
            return {
                "done": False,
                "name": clean_name,
                "step": step,
                "total": 3,
                "rms": round(rms, 4),
                "next_prompt": _ENROLL_PHRASES[step],
            }

        v = _get_vault()
        profile = v.add_admin_profile(name=clean_name, embeddings=buf)
        v.record_audit(actor="admin", event="studio_admin_enrolled", detail=clean_name)
        enroll_sessions.pop(clean_name, None)
        return {
            "done": True,
            "name": clean_name,
            "step": 3,
            "total": 3,
            "rms": round(rms, 4),
            "admin": profile,
            "admins": v.list_admins_public(),
        }

    @app.delete("/voice/admins/{admin_id}")
    async def delete_voice_admin(admin_id: str) -> dict:
        v = _get_vault()
        removed = v.remove_admin_profile(admin_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Admin {admin_id!r} not found")
        v.record_audit(actor="admin", event="studio_admin_removed", detail=admin_id)
        return {"ok": True, "admins": v.list_admins_public()}

    @app.get("/providers")
    async def providers() -> dict:
        from .planner.providers import provider_status_report

        return await provider_status_report()

    @app.get("/playbooks")
    async def list_playbooks() -> dict:
        store = PlaybookStore(_get_vault())
        items = store.list_public()
        return {"ok": True, "count": len(items), "playbooks": items}

    @app.delete("/playbooks/{playbook_id}")
    async def delete_playbook(playbook_id: str) -> dict:
        store = PlaybookStore(_get_vault())
        removed = store.delete(playbook_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Playbook {playbook_id!r} not found")
        return {"ok": True, "playbooks": store.list_public()}

    @app.post("/settings/preferences")
    async def update_preferences(req: PreferencesUpdateRequest) -> dict:
        v = _get_vault()
        d = v.load()
        d.earcons_enabled = bool(req.earcons_enabled)
        v.save(d)
        return {"ok": True, "earcons_enabled": d.earcons_enabled}

    @app.get("/settings/voice")
    async def get_voice_settings() -> dict:
        from .audio.tts import VOICE_PRESETS, resolve_voice_preset

        raw_persona = "gemini_kore"
        try:
            raw_persona = _get_vault().load().voice_persona
        except Exception:
            pass
        active = resolve_voice_preset(raw_persona)
        return {
            "ok": True,
            "voice_persona": active.id,
            "presets": [p.to_public() for p in VOICE_PRESETS.values()],
        }

    @app.post("/settings/voice")
    async def update_voice_settings(req: VoiceSettingsRequest) -> dict:
        from .audio.tts import resolve_voice_preset

        preset = resolve_voice_preset(req.voice_persona)
        v = _get_vault()
        d = v.load()
        d.voice_persona = preset.id
        v.save(d)
        return {"ok": True, "voice_persona": preset.id, "preset": preset.to_public()}

    @app.post("/voice/test")
    async def test_voice_sample(req: VoiceTestRequest) -> dict:
        from .audio.tts import HumanHybridTTS, resolve_voice_preset

        persona = req.voice_persona
        if not persona:
            try:
                persona = _get_vault().load().voice_persona
            except Exception:
                persona = "gemini_kore"
        preset = resolve_voice_preset(persona)
        sample = (req.text or "").strip() or (
            "Hey! I'm Dot — all set and ready whenever you need a hand."
            if preset.id in {"ava_multi", "kokoro_local", "elevenlabs_aria", "elevenlabs_adam"}
            else "Hey! I'm Dot — all set, jab bhi kaam ho bas bol dena."
        )
        tts = rt.tts if rt.tts is not None else HumanHybridTTS(default_persona=preset.id)
        if isinstance(tts, HumanHybridTTS):
            prev_provider = tts._persona_provider
            tts._persona_provider = lambda: preset.id
            try:
                await tts.speak(sample)
            finally:
                tts._persona_provider = prev_provider
        else:
            await tts.speak(sample)
        return {"ok": True, "voice_persona": preset.id, "spoken": sample}

    @app.get("/tasks")
    async def list_tasks() -> dict:
        sched = _get_scheduler()
        return {
            "ok": True,
            "active_count": sched.active_count,
            "gui_busy": sched.gui_busy,
            "tasks": sched.list_public(),
        }

    @app.post("/tasks/submit")
    async def submit_task(req: TaskSubmitRequest) -> dict:
        goal = req.goal.strip()
        if not goal:
            raise HTTPException(status_code=400, detail="goal cannot be empty")
        rec = _get_scheduler().submit(goal, input_source="typed", mode_override=req.mode)
        return {"ok": True, "task": rec.to_public()}

    @app.post("/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str) -> dict:
        sched = _get_scheduler()
        if task_id == "all":
            n = sched.cancel_all("studio")
            return {"ok": True, "cancelled": n, "tasks": sched.list_public()}
        ok = sched.cancel(task_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Active task {task_id!r} not found")
        return {"ok": True, "tasks": sched.list_public()}

    @app.get("/blackboard")
    async def get_blackboard() -> dict:
        items = _get_blackboard().list_public()
        return {"ok": True, "count": len(items), "items": items}

    @app.delete("/blackboard")
    async def clear_blackboard() -> dict:
        cleared = _get_blackboard().clear()
        return {"ok": True, "cleared": cleared, "items": []}

    @app.get("/profile")
    async def get_profile() -> dict:
        return {"ok": True, "facts": _get_vault().get_personal_facts()}

    @app.post("/profile")
    async def update_profile(req: ProfileUpdateRequest) -> dict:
        facts = _get_vault().update_personal_facts(req.facts)
        return {"ok": True, "facts": facts}

    @app.get("/brain/summary")
    async def get_brain_summary() -> dict:
        return _get_brain().summary_public(limit=25)

    @app.get("/watchdogs")
    async def list_watchdogs() -> dict:
        _sync_adapter_refs()
        mgr = _get_watchdog_manager()
        items = mgr.list_watchdogs()
        return {"ok": True, "count": len(items), "watchdogs": items}

    @app.post("/watchdogs")
    async def create_watchdog(req: WatchdogCreateRequest) -> dict:
        _sync_adapter_refs()
        goal = req.goal.strip()
        if not goal:
            raise HTTPException(status_code=400, detail="goal cannot be empty")
        mgr = _get_watchdog_manager()
        wd = mgr.add_watchdog(
            goal,
            label=req.label,
            interval_minutes=req.interval_minutes,
            kind=req.kind,
            target=req.target,
            condition_op=req.condition_op,
            threshold=req.threshold,
            match_text=req.match_text,
        )
        return {"ok": True, "watchdog": wd, "watchdogs": mgr.list_watchdogs()}

    @app.post("/watchdogs/{watchdog_id}/run")
    async def run_watchdog_now(watchdog_id: str) -> dict:
        _sync_adapter_refs()
        mgr = _get_watchdog_manager()
        res = await mgr.trigger_now(watchdog_id)
        if res is None:
            raise HTTPException(status_code=404, detail=f"Watchdog {watchdog_id!r} not found")
        return {"ok": True, **res, "watchdogs": mgr.list_watchdogs()}

    @app.delete("/watchdogs/{watchdog_id}")
    async def remove_watchdog(watchdog_id: str) -> dict:
        mgr = _get_watchdog_manager()
        ok = mgr.remove_watchdog(watchdog_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Watchdog {watchdog_id!r} not found")
        return {"ok": True, "watchdogs": mgr.list_watchdogs()}

    @app.delete("/brain/lessons/{lesson_id}")
    async def delete_brain_lesson(lesson_id: int) -> dict:
        br = _get_brain()
        removed = br.delete_lesson(lesson_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"Lesson {lesson_id} not found")
        return br.summary_public(limit=25)

    @app.post("/brain/clear")
    async def clear_brain() -> dict:
        br = _get_brain()
        br.clear()
        return br.summary_public(limit=25)

    if debug:
        from .safety.tiers import ActionSpec

        @app.post("/debug/tier2-demo")
        async def tier2_demo() -> dict:
            """Runs a fake Tier 2 action through the real gate (adapter never deletes anything in Phase 1)."""
            action = ActionSpec(kind="file.delete", args={"path": "~/Desktop/dot-demo.txt"})
            result = await rt.router.execute(action)
            return result.model_dump(mode="json")

    @app.websocket("/ws/hud")
    async def ws_hud(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin not in ALLOWED_ORIGINS:
            log.warning("rejecting websocket from origin %s", origin)
            await ws.close(code=1008)
            return
        await ws.accept()
        rt.clients.add(ws)
        await ws.send_json(rt.snapshot_message())
        try:
            while True:
                raw = await ws.receive_text()
                reply = await rt.handle_frame(raw)
                if reply is not None:
                    await ws.send_json(reply)
        except WebSocketDisconnect:
            pass
        finally:
            rt.clients.discard(ws)

    @app.websocket("/ws/browser")
    async def ws_browser(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin not in ALLOWED_ORIGINS and not (
            isinstance(origin, str) and origin.startswith(ALLOWED_BROWSER_EXT_PREFIXES)
        ):
            log.warning("rejecting /ws/browser websocket from origin %s", origin)
            await ws.close(code=1008)
            return
        await ws.accept()
        BROWSER_HUB.register(ws, asyncio.get_running_loop())
        try:
            while True:
                raw = await ws.receive_text()
                BROWSER_HUB.handle_incoming(raw)
        except WebSocketDisconnect:
            pass
        finally:
            BROWSER_HUB.unregister(ws)

    return app
