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
from .os_control.browser_bridge import BROWSER_HUB
from .runtime import DotRuntime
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


def create_app(runtime: Optional[DotRuntime] = None, voice: bool = False, debug: bool = False) -> FastAPI:
    rt = runtime or DotRuntime()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if voice:
            from .voice_boot import start_voice

            task = await start_voice(rt)
        yield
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
        playbook_count = 0
        try:
            v = _get_vault()
            admins = v.list_admins_public()
            voice_enrolled = len(admins) > 0
            vd = v.load()
            earcons_enabled = bool(vd.earcons_enabled)
            playbook_count = len(vd.playbooks)
        except Exception:
            pass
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
            "playbook_count": playbook_count,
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
