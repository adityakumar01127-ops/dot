#!/usr/bin/env bash
# Launch Dot local daemon (127.0.0.1:8765) + Tauri floating HUD together.
# Reuses an already-running daemon on :8765 unless --restart is passed.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

RESTART=0
if [ "${1:-}" = "--restart" ]; then
  RESTART=1
fi

DAEMON_PID=""
cleanup() {
  if [ -n "${DAEMON_PID}" ] && kill -0 "${DAEMON_PID}" 2>/dev/null; then
    echo "Stopping Dot daemon (PID ${DAEMON_PID})..."
    kill "${DAEMON_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

if curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then
  if [ "${RESTART}" -eq 1 ]; then
    echo "Restarting existing Dot daemon on 127.0.0.1:8765..."
    OLD_PIDS="$(lsof -ti :8765 -sTCP:LISTEN 2>/dev/null || true)"
    if [ -n "${OLD_PIDS}" ]; then
      kill ${OLD_PIDS} 2>/dev/null || true
      sleep 1
    fi
  else
    echo "Dot daemon is already running on http://127.0.0.1:8765 (reusing it; pass --restart to restart)."
  fi
fi

if ! curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then
  echo "Starting Dot voice daemon on http://127.0.0.1:8765..."
  (cd "${ROOT_DIR}/services/dot-daemon" && uv run python -m dot_daemon --voice --debug) &
  DAEMON_PID=$!

  # Wait up to 20s for daemon health endpoint
  for _ in $(seq 1 40); do
    if curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

echo "Launching Dot floating HUD..."
npm run dev:dot
