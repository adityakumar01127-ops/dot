#!/usr/bin/env bash
# Launch Dot local daemon (127.0.0.1:8765) + Tauri floating HUD together.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

DAEMON_PID=""
cleanup() {
  if [ -n "${DAEMON_PID}" ] && kill -0 "${DAEMON_PID}" 2>/dev/null; then
    echo "Stopping Dot daemon (PID ${DAEMON_PID})..."
    kill "${DAEMON_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "Starting Dot voice daemon on http://127.0.0.1:8765..."
(cd "${ROOT_DIR}/services/dot-daemon" && uv run python -m dot_daemon --voice --debug) &
DAEMON_PID=$!

# Wait up to 15s for daemon health endpoint
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

echo "Launching Dot floating HUD..."
npm run dev:dot
