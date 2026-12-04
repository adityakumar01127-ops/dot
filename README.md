# Dot — Autonomous Cross-Device OS Agent

**Dot** is a downloadable, local-first, voice- and text-controlled autonomous OS agent with a zero-obstruction **"dot-size" floating HUD** (`12px` idle carbon dot snapped to your screen edge).

It watches your live Accessibility UI tree + screen locally, routes through a **4-tier zero-cost AI cascade**, enforces **deterministic Tier 0 / 1 / 2 security guardrails outside the LLM**, and locks spoken commands to your encrypted **Admin voiceprint**.

---

## Key Features

- **Five-State Progressive Disclosure HUD (`apps/dot-hud` — Tauri v2, < 35 MB idle RAM):**
  1. `DORMANT` — `12px` carbon dot snapped to the nearest screen edge (click-through outside hitbox).
  2. `LISTENING` — `16px` cobalt breathing ring on wake phrase (`"Hey Dot"` / `"Suno Dot"` / `"हे डॉट"`).
  3. `ACTING` — Compact `200×48px` pill with live action verb, smooth waveform, and instant stop button.
  4. `CONFIRM` — Minimal edge popover (`Approve` / `Cancel`) for Tier 2 destructive actions.
  5. `INTERACT` — Compact `320×190px` card for silent text commands, disambiguation chips, and Admin auth prompts.
- **4-Tier Zero-Cost AI Cascade (`services/dot-daemon`):**
  - **Text/AX Fast-Lane:** Sub-second (`~600–900 ms`) routing to free `Groq` / `Cerebras` endpoints for text/AX steps.
  - **Multimodal Vision Pool:** Free `Google Gemini` + `Gemma 4` + `OpenRouter :free` vision models for screen grounding.
  - **Local AI Auto-Discovery:** Automatically detects local `Ollama`, `LM Studio`, `Jan`, or `llama.cpp` servers.
  - **Offline Skill Brain:** Deterministic local OS + Accessibility Tree fallback that works even with zero internet.
- **100% Local Audio & Privacy:**
  - Continuous mic audio, VAD (`Silero VAD`), and Speech-to-Text (`mlx-whisper` Metal GPU on Apple Silicon, `faster-whisper` on Intel/Windows/Linux) stay strictly on device.
  - Daemon binds strictly to `127.0.0.1:8765`.
- **Deterministic Security Guardrails (Enforced Outside the LLM):**
  - **Admin Voice Biometrics + Silent Shield:** Encrypted voiceprint vault (`~/.dot/vault.enc`, AES-256-GCM backed by OS Keychain) with Touch ID / PIN fallback. Unknown speakers are silently blocked.
  - **Tier 0 (Auto):** Read-only UI inspection, scrolling, window focus, media/volume controls.
  - **Tier 1 (Reversible):** Opening apps/URLs, browser search, non-password typing.
  - **Tier 2 (Human Gate):** File deletion, shell commands, external messages/emails, password fields — always requires explicit Admin `CONFIRM`.
  - **Hardware Kill-Switch:** Global `Cmd+Shift+Esc` (macOS) / `Ctrl+Shift+Esc` (Windows/Linux) aborts all active actions immediately.

---

## Supported Devices & Download Packages

| Platform | Architecture | Installer Package (GitHub Releases) | Daemon & OS Control Status |
|---|---|---|---|
| **macOS** | Apple Silicon (`M1–M5`, `arm64`) | `Dot_*_aarch64.dmg` | **Full Native** — Metal `mlx-whisper` STT, Quartz clicks/typing, AXUIElement tree, Screen Capture, Touch ID |
| **macOS** | Intel (`x86_64`) | `Dot_*_x64.dmg` | **Full Native** — `faster-whisper` STT, Quartz clicks/typing, AXUIElement tree, Screen Capture |
| **Windows 10 / 11** | `x86_64` | `Dot_*_x64-setup.exe` / `.msi` | **Public Beta** — Floating HUD, `faster-whisper` Voice, App/URL/Web Search, Window info *(full UIA input in progress)* |
| **Linux** | `x86_64` (X11 / Wayland) | `Dot_*_amd64.AppImage` / `.deb` | **Public Beta** — Floating HUD, `faster-whisper` Voice, `xdg-open` App/URL/Web Search *(full AT-SPI input in progress)* |
| **Android 8.0+** | `arm64-v8a` | `apps/dot-android/` *(Phase 4)* | Planned Kotlin `AccessibilityService` + `WindowManager` floating dot companion |
| **iOS / iPadOS** | — | Not applicable | Scoped to App Intents only (iOS does not permit third-party floating overlays or cross-app touch injection) |

---

## Quick Install & Activation

For full per-device instructions, OS permission screenshots/paths, and troubleshooting, see **[docs/INSTALL_AND_ACTIVATION.md](docs/INSTALL_AND_ACTIVATION.md)**.

### macOS & Linux (One-Command Setup)

```bash
curl -fsSL https://raw.githubusercontent.com/adityakumar01127-ops/dot/main/scripts/install.sh | bash
```

Or from a local clone:

```bash
./scripts/install.sh
```

### Windows 10 / 11 (PowerShell)

```powershell
git clone https://github.com/adityakumar01127-ops/dot.git
cd dot
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

### 3-Step Activation

1. **Add at least one free AI key** to `.env` (created automatically from `.env.example`), or run **Ollama** locally:
   - **Groq Free** (recommended fast-lane, no card): `GROQ_API_KEY` from [console.groq.com/keys](https://console.groq.com/keys)
   - **Google AI Studio** (free Gemini + Gemma 4 vision): `GEMINI_API_KEY` from [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
   - **OpenRouter Free** (`:free` vision fallback): `OPENROUTER_API_KEY` from [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys)
2. **Launch Dot** (starts local daemon on `127.0.0.1:8765` + floating dot HUD):
   - **macOS / Linux:** `./scripts/start-dot.sh`
   - **Windows:** `.\scripts\start-dot.ps1`
3. **Grant OS Permissions & Enroll Your Voice:**
   - **macOS:** Enable **Microphone**, **Accessibility**, and **Screen Recording** for your terminal/app in *System Settings → Privacy & Security*.
   - **Optional Admin Voice Lock:** Run `cd services/dot-daemon && uv run python -m dot_daemon.tools.enroll_admin` (or say `"Hey Dot, enroll my voice"`).

---

## Global Controls & First Commands

- **Kill-Switch (Abort Everything):** `Cmd+Shift+Esc` (macOS) / `Ctrl+Shift+Esc` (Windows & Linux)
- **Toggle Text Console (`INTERACT`):** `Cmd+Shift+Space` (macOS) / `Ctrl+Shift+Space` (Windows & Linux)
- **Try saying:**
  - *"Hey Dot, open YouTube and search Godzilla"*
  - *"Play the first video"*
  - *"Volume 40%"* / *"Scroll down"* / *"Close tab"*
  - *"Hey Dot, open Safari"* / *"Photos kholo aur pehli photo dikhao"*

---

## Monorepo Architecture & Development

- `packages/dot-protocol/` — Shared JSON-RPC 2.0 WebSocket schemas (`@dot/protocol` Zod + `dot-protocol` Pydantic v2) verified against shared fixtures.
- `apps/dot-hud/` — Thin Tauri v2 (Rust + Vite + TypeScript) floating dot overlay.
- `services/dot-daemon/` — Local Python 3.12 FastAPI WebSocket daemon (`127.0.0.1:8765`).
- `scripts/` — Device-aware installers (`install.sh`, `install.ps1`) and launchers (`start-dot.sh`, `start-dot.ps1`).
- `.github/workflows/` — Cross-platform CI (`ci.yml`) and tag-triggered multi-OS installer release pipeline (`release.yml`).

### Run All Automated Tests

```bash
npm run test:ts                                   # @dot/protocol + dot-hud (Vitest)
cd services/dot-daemon && uv run pytest -q        # Python daemon (pytest)
cd apps/dot-hud/src-tauri && cargo test           # Rust Tauri HUD (cargo test)
```
