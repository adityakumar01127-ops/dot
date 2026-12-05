"""FastAPI app factory: /ws/hud (JSON-RPC over WebSocket) and /healthz."""
from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .runtime import DotRuntime
from .trace import TRACE_PATH

log = logging.getLogger(__name__)

ALLOWED_ORIGINS = {None, "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                   "http://localhost:1420", "http://127.0.0.1:1420"}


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
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    app.state.runtime = rt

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
        try:
            from .security.vault import AdminVault

            voice_enrolled = AdminVault().is_voice_enrolled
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
            "stt_model": os.environ.get("DOT_STT_MODEL", "mlx-community/whisper-large-v3-turbo-q4"),
            "recent_events": recent_events,
        }

    @app.get("/providers")
    async def providers() -> dict:
        from .planner.providers import provider_status_report

        return await provider_status_report()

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

    return app
