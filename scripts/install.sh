#!/usr/bin/env bash
# Dot — Cross-Platform Installer (macOS Apple Silicon, macOS Intel, Linux)
# Usage:
#   ./scripts/install.sh
#   curl -fsSL https://raw.githubusercontent.com/adityakumar01127-ops/dot/main/scripts/install.sh | bash
set -euo pipefail

REPO_URL="https://github.com/adityakumar01127-ops/dot.git"
INSTALL_DIR="${DOT_INSTALL_DIR:-$HOME/dot}"

OS="$(uname -s)"
ARCH="$(uname -m)"

echo "=================================================="
echo "  Dot OS Agent — Device-Aware Installer (v0.4.0)"
echo "=================================================="
echo "Detected device: ${OS} (${ARCH})"

# 1. Locate or clone repository
if [ -f "./services/dot-daemon/pyproject.toml" ] && [ -f "./apps/dot-hud/package.json" ]; then
  ROOT_DIR="$(pwd)"
  echo "Using existing local repo: ${ROOT_DIR}"
else
  if [ ! -d "${INSTALL_DIR}/.git" ]; then
    echo "Cloning Dot into ${INSTALL_DIR}..."
    git clone "${REPO_URL}" "${INSTALL_DIR}"
  else
    echo "Updating existing Dot checkout in ${INSTALL_DIR}..."
    git -C "${INSTALL_DIR}" pull --ff-only || true
  fi
  ROOT_DIR="${INSTALL_DIR}"
fi

cd "${ROOT_DIR}"

# 2. Ensure `uv` (fast Python 3.12 toolchain) is installed
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv (Python package manager)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

# 3. Check Node.js & Rust (required for building/running the Tauri v2 floating HUD from source)
if ! command -v node >/dev/null 2>&1; then
  echo "WARNING: Node.js 20+ not found. Install Node.js (https://nodejs.org) to run the Tauri HUD from source,"
  echo "         or download a prebuilt installer from GitHub Releases."
fi

if ! command -v cargo >/dev/null 2>&1; then
  echo "NOTE: Rust/Cargo not found. Install via https://rustup.rs if building the Tauri HUD from source."
fi

# 4. Install Python daemon dependencies matched to this device
echo ""
echo "Installing Dot local daemon dependencies for ${OS} (${ARCH})..."
pushd "${ROOT_DIR}/services/dot-daemon" >/dev/null
if [ "${OS}" = "Darwin" ]; then
  if [ "${ARCH}" = "arm64" ]; then
    echo "-> Apple Silicon detected: installing Voice + macOS Quartz/AX + Metal MLX Whisper STT"
  else
    echo "-> macOS Intel detected: installing Voice + macOS Quartz/AX + Faster-Whisper STT"
  fi
  uv sync --python 3.12 --extra voice --extra macos
elif [ "${OS}" = "Linux" ]; then
  echo "-> Linux detected: installing Voice (Faster-Whisper + Silero VAD + Kokoro TTS)"
  echo "   Tip: ensure PortAudio & WebKitGTK are installed for mic + Tauri HUD:"
  echo "   sudo apt-get install -y libportaudio2 xdotool libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev"
  uv sync --python 3.12 --extra voice
else
  echo "Unsupported POSIX OS: ${OS}. On Windows, run scripts/install.ps1 in PowerShell."
  exit 1
fi
popd >/dev/null

# 5. Install JS/TS workspace packages if npm is present
if command -v npm >/dev/null 2>&1; then
  echo ""
  echo "Installing Dot HUD & Protocol workspace packages..."
  npm install
fi

# 6. Create .env from template if missing
if [ ! -f "${ROOT_DIR}/.env" ]; then
  cp "${ROOT_DIR}/.env.example" "${ROOT_DIR}/.env"
  echo ""
  echo "Created ${ROOT_DIR}/.env from .env.example."
fi

echo ""
echo "=================================================="
echo "  Dot Installation Complete!"
echo "=================================================="
echo "Next steps to activate Dot:"
echo "  1) Add at least ONE free AI key in ${ROOT_DIR}/.env (or run Ollama locally):"
echo "     - Groq Free (~600ms, no card):     https://console.groq.com/keys"
echo "     - Google AI Studio (Gemini/Gemma): https://aistudio.google.com/apikey"
echo "     - OpenRouter Free (:free vision):  https://openrouter.ai/settings/keys"
echo "  2) Launch Dot:"
if [ "${OS}" = "Darwin" ]; then
  echo "     - Standalone signed macOS app (recommended): npm run install:app"
  echo "     - Or terminal launcher:                      ./scripts/start-dot.sh"
else
  echo "     ./scripts/start-dot.sh"
fi
if [ "${OS}" = "Darwin" ]; then
  echo "  3) Grant macOS Permissions (System Settings > Privacy & Security):"
  echo "     - Microphone (for voice wake & STT)"
  echo "     - Accessibility (for Quartz clicks, typing & UI tree)"
  echo "     - Screen Recording (for visual screen grounding)"
fi
echo "  4) Enroll your Admin voiceprint (optional, recommended):"
echo "     cd ${ROOT_DIR}/services/dot-daemon && uv run python -m dot_daemon.tools.enroll_admin"
echo ""
