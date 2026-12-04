# Puni

Cross-device voice-, hand-, and eye-controlled autonomous OS agent with a zero-obstruction "dot-size" floating HUD.

## Monorepo Structure

- `packages/puni-protocol/` — Shared JSON-RPC 2.0 WebSocket schemas (`@puni/protocol` in Zod + `puni-protocol` in Pydantic v2) validated against shared fixtures.
- `apps/puni-dot/` — Thin Tauri v2 (Rust + Vite + TypeScript) floating HUD (`DORMANT` -> `LISTENING` -> `ACTING` -> `CONFIRM`) with global kill-switch (`CmdOrCtrl+Shift+Escape`).
- `services/puni-daemon/` — Local Python 3.12 FastAPI WebSocket daemon (`127.0.0.1:8765`) hosting audio/VAD/STT/TTS adapters, barge-in controller, macOS/Windows active-window & AX inspector adapters, and deterministic Tier 0/1/2 permission router.

## Quickstart

### 1. Run Automated Test Suites

```zsh
npm run test:ts
cd services/puni-daemon && uv run pytest -q
cd apps/puni-dot/src-tauri && cargo test
```

### 2. Run Daemon & Floating Dot

```zsh
# Terminal 1 — Start local daemon (binds strictly to 127.0.0.1:8765)
cd services/puni-daemon
uv run python -m puni_daemon --debug

# Terminal 2 — Launch Tauri floating dot HUD
npm run dev:dot

# Terminal 3 — Demo all 4 HUD states & Tier 2 confirmation gate
npm run demo
```

### 3. Enable On-Device Voice Pipeline (Optional Extra)

```zsh
cd services/puni-daemon
uv sync --extra voice --extra macos
uv run python -m puni_daemon --voice
```

## Deterministic Security Guardrails

- **Tier 0 (Auto):** Read-only UI tree inspection, scrolling, window focus, media control.
- **Tier 1 (Reversible):** Typing into non-password fields, opening apps.
- **Tier 2 (Mandatory Human Gate):** File deletion/overwrite, sending messages/emails, shell execution, password fields, payment/checkout actions. Blocks in `CONFIRM` state until explicit user approval (auto-denies on 15s timeout or `agent.interrupt`).
- **Kill Switch:** Press `Cmd+Shift+Esc` (macOS) / `Ctrl+Shift+Esc` (or fallback `CmdOrCtrl+Alt+Shift+K` if OS-reserved) at any time to immediately halt TTS, cancel in-flight tasks, abort pending Tier 2 gates, and return HUD to `DORMANT`.
