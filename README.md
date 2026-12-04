# Dot

Cross-device, Admin-locked voice-, hand-, and eye-controlled autonomous OS agent with a zero-obstruction "dot-size" floating HUD.

## Monorepo Structure

- `packages/dot-protocol/` — Shared JSON-RPC 2.0 WebSocket schemas (`@dot/protocol` in Zod + `dot-protocol` in Pydantic v2) validated against shared fixtures.
- `apps/dot-hud/` — Thin Tauri v2 (Rust + Vite + TypeScript) floating HUD (`DORMANT` → `LISTENING` → `ACTING` → `CONFIRM` → `INTERACT`) with global kill-switch (`CmdOrCtrl+Shift+Escape`) and quick console (`CmdOrCtrl+Shift+Space`).
- `services/dot-daemon/` — Local Python 3.12 FastAPI WebSocket daemon (`127.0.0.1:8765`) hosting Apple Silicon Metal STT (`mlx-whisper`), bilingual TTS (`Rishi`/`Lekha` + `Kokoro-82M`), WeSpeaker ONNX Admin voice biometrics, live screen watcher + Quartz executor, and deterministic Tier 0/1/2 permission router.

## Quickstart

### 1. Run Automated Test Suites

```zsh
npm run test:ts
cd services/dot-daemon && uv run pytest -q
cd apps/dot-hud/src-tauri && cargo test
```

### 2. Run Daemon & Floating Dot

```zsh
# Terminal 1 — Start local daemon (binds strictly to 127.0.0.1:8765)
cd services/dot-daemon
uv run python -m dot_daemon --voice --debug

# Terminal 2 — Launch Tauri floating dot HUD
npm run dev:dot

# Terminal 3 — Enroll Admin voiceprint (30s, or say "Hey Dot, enroll my voice")
cd services/dot-daemon
uv run python -m dot_daemon.tools.enroll_admin
```
