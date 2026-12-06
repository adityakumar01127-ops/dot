# Dot — Autonomous Cross-Device OS Agent (`v0.4.0`)

**Dot** is a downloadable, local-first, voice- and text-controlled autonomous OS agent with a zero-obstruction **"dot-size" floating HUD** (`12px` idle carbon dot snapped to your screen edge) and **Dot Studio** (7-tab zero-terminal setup & control center).

It watches your live Accessibility UI tree + screen locally, runs concurrent background tasks via `TaskScheduler` + `Blackboard`, routes through a **4-tier zero-cost AI cascade**, speaks with **Gemini 3.8 Generative Human TTS** (plus optional **ElevenLabs Flash v2.5**), enforces **deterministic Tier 0 / 1 / 2 security guardrails outside the LLM**, and locks spoken commands to your encrypted **Admin voiceprint**.

---

## Key Features

- **Five-State Progressive Disclosure HUD (`apps/dot-hud` — Tauri v2, < 35 MB idle RAM):**
  1. `DORMANT` — `12px` carbon dot snapped to the nearest screen edge (click-through outside hitbox).
  2. `LISTENING` — `16px` cobalt breathing ring on wake phrase (`"Hey Dot"` / `"Suno Dot"` / `"हे डॉट"`).
  3. `ACTING` — Compact `200×48px` pill with live action verb, smooth waveform, and instant stop button.
  4. `CONFIRM` — Minimal edge popover (`Approve` / `Cancel`) for Tier 2 destructive actions.
  5. `INTERACT` — Compact `320×190px` card for silent text commands, rich replies, disambiguation chips, and Admin auth prompts.
- **Dot Studio & Zero-Terminal Launch:**
  - Standalone `/Applications/Dot.app` on macOS with menu-bar tray controls, optional **Auto-Start on Login**, and an embedded **Dot Studio** (`Setup & Packages`, `OS Permissions`, `AI Brains & Keys`, `Voice Lock & Admins`, `Playbooks & Prefs`, `Tasks & Memory`, `Live Activity`).
- **v0.4.0 Concurrent Multitasking & Native File Creation:**
  - **Concurrent `TaskScheduler` + `BlackboardStore`:** Run multiple headless research/file tasks in parallel while using GUI actions seamlessly.
  - **Headless Web Research:** Fast `web.search` and `web.fetch` (with resilient RSS/HTML fallbacks) without hijacking your browser.
  - **Native Office & PDF Creators:** Generate polished `.pptx` presentations, `.docx` documents, `.xlsx` spreadsheets, and `.pdf` reports directly to `~/Downloads`.
  - **Local File & App Tools:** `file.read`, `file.write`, fast non-Spotlight `file.search`, `app.open`, `app.quit`, and native macOS Notes, Mail, Reminders, Calendar, and Finder bridges.
- **Studio-Grade Human Voice (English, Hinglish & Hindi):**
  - **Gemini 3.8 Generative TTS (Default):** Expressive human voices (`Kore`, `Puck`, `Aoede`, `Zephyr`) using your existing `GEMINI_API_KEY`.
  - **ElevenLabs Flash v2.5 (Optional):** Native `Aria` and `Adam` presets via `ELEVENLABS_API_KEY` in Dot Studio.
  - **Automatic Fallback Chain:** `Gemini 3.8 TTS` / `ElevenLabs` → `Edge Neural` → `Kokoro-82M` (offline) → `macOS say`, with instant barge-in cancellation.
- **4-Tier Zero-Cost AI Cascade (`services/dot-daemon`):**
  - **Text/AX Fast-Lane:** Sub-second (`~600–900 ms`) routing to free `Groq` / `Cerebras` endpoints.
  - **Multimodal Vision Pool:** Free `Google Gemini` + `Gemma 4` + `OpenRouter :free` vision models for screen grounding.
  - **Local AI Auto-Discovery:** Automatically detects local `Ollama`, `LM Studio`, `Jan`, or `llama.cpp` servers.
  - **Offline Skill Brain:** Deterministic local OS + Accessibility Tree fallback that works with zero internet.
- **100% Local Audio & Deterministic Security Guardrails:**
  - Continuous mic audio, VAD (`Silero VAD`), and STT (`mlx-whisper` Metal GPU on Apple Silicon, `faster-whisper` on Intel/Windows/Linux) stay strictly on device. Daemon binds strictly to `127.0.0.1:8765`.
  - **Admin Voice Biometrics + Silent Shield:** Encrypted voiceprint vault (`~/.dot/vault.enc`, AES-256-GCM backed by OS Keychain) with Touch ID / PIN fallback.
  - **Tier 0 (Auto) / Tier 1 (Reversible) / Tier 2 (Mandatory Human `CONFIRM` Gate)** enforced deterministically outside the LLM.
  - **Hardware Kill-Switch:** Global `Cmd+Shift+Esc` (macOS) / `Ctrl+Shift+Esc` (Windows/Linux) aborts all active actions immediately.

---

## Supported Devices & Download Packages

| Platform | Architecture | Installer Package (GitHub Releases) | Daemon & OS Control Status |
|---|---|---|---|
| **macOS** | Apple Silicon (`M1–M5`, `arm64`) | `Dot_*_aarch64.dmg` | **Full Native** — Metal `mlx-whisper` STT, Quartz clicks/typing, AXUIElement tree, Screen Capture, Touch ID, Notes/Mail/Calendar bridges |
| **macOS** | Intel (`x86_64`) | `Dot_*_x64.dmg` | **Full Native** — `faster-whisper` STT, Quartz clicks/typing, AXUIElement tree, Screen Capture |
| **Windows 10 / 11** | `x86_64` | `Dot_*_x64-setup.exe` / `.msi` | **Public Beta** — Floating HUD, Dot Studio, `faster-whisper` Voice, App/URL/Web Search, Multitasking |
| **Linux** | `x86_64` (X11 / Wayland) | `Dot_*_amd64.AppImage` / `.deb` | **Public Beta** — Floating HUD, Dot Studio, `faster-whisper` Voice, `xdg-open` App/URL/Web Search |
| **Android 8.0+** | `arm64-v8a` | `Dot-Android.apk` | **Public Beta** — Kotlin `AccessibilityService` + `WindowManager` floating dot companion (`apps/dot-android/`) |
| **iOS / iPadOS** | — | `apps/dot-ios/` (Xcode) | SwiftUI Dynamic Island + Siri App Intents + Action Button (scoped per iOS platform boundaries) |

---

## Quick Install & Activation

For full per-device instructions, OS permission details, and troubleshooting, see **[docs/INSTALL_AND_ACTIVATION.md](docs/INSTALL_AND_ACTIVATION.md)**.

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

### 3-Step Activation (Zero-Terminal via Dot Studio)

1. **Launch Dot:**
   - **macOS (Recommended standalone app):** Run `npm run install:app` once to build, code-sign, and open `/Applications/Dot.app` (or install `Dot_*_aarch64.dmg` from GitHub Releases). Enable **Auto-Start on Login** in Dot Studio so you never need Terminal again.
   - **CLI Launcher (macOS / Linux / Windows):** `./scripts/start-dot.sh` or `.\scripts\start-dot.ps1`.
2. **Add at least one free AI key** in **Dot Studio → 3. AI Brains & Keys** (saved locally to `.env`), or run **Ollama** locally:
   - **Groq Free** (fast-lane ~600 ms, no card): `GROQ_API_KEY` from [console.groq.com/keys](https://console.groq.com/keys)
   - **Google AI Studio** (Gemini vision + Gemini 3.8 Human Voice): `GEMINI_API_KEY` from [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
   - **OpenRouter Free** (`:free` vision fallback): `OPENROUTER_API_KEY` from [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys)
   - **ElevenLabs** *(optional)*: `ELEVENLABS_API_KEY` for native ElevenLabs Flash v2.5 voices
3. **Grant OS Permissions & Enroll Your Voice:**
   - Open **Dot Studio → 2. OS Permissions** and grant **Accessibility**, **Screen Recording**, and **Microphone**, then click **Restart Daemon After Granting**.
   - *(Optional)* Open **Dot Studio → 4. Voice Lock & Admins** to enroll your encrypted Admin voiceprint in 30 seconds.

---

## Global Controls & First Commands

- **Kill-Switch (Abort Everything):** `Cmd+Shift+Esc` (macOS) / `Ctrl+Shift+Esc` (Windows & Linux)
- **Toggle Text Console (`INTERACT`):** `Cmd+Shift+Space` (macOS) / `Ctrl+Shift+Space` (Windows & Linux)
- **Try saying:**
  - *"Hey Dot, research top AI coding agents and save a presentation to Downloads"*
  - *"Hey Dot, open YouTube and play the latest video"*
  - *"Create an Excel budget tracker for this month"*
  - *"Volume 40%"* / *"Scroll down"* / *"Close Safari"* / *"Photos kholo"*

---

## Monorepo Architecture & Development

- `packages/dot-protocol/` — Shared JSON-RPC 2.0 WebSocket schemas (`@dot/protocol` Zod + `dot-protocol` Pydantic v2) verified against shared fixtures.
- `apps/dot-hud/` — Thin Tauri v2 (Rust + Vite + TypeScript) floating dot overlay + Dot Studio UI.
- `services/dot-daemon/` — Local Python 3.12 FastAPI WebSocket daemon (`127.0.0.1:8765`).
- `apps/dot-browser-ext/` — Optional MV3 WebSocket DOM bridge extension (`/ws/browser`).
- `apps/dot-web/` — Vite download & interactive HUD preview portal.
- `apps/dot-android/` & `apps/dot-ios/` — Mobile companion packages.
- `scripts/` — Device-aware installers (`install.sh`, `install.ps1`), signed macOS builder (`build-macos-app.sh`), and launchers (`start-dot.sh`, `start-dot.ps1`).
- `.github/workflows/` — Cross-platform CI (`ci.yml`) and tag-triggered multi-OS installer release pipeline (`release.yml`).

### Build & Test Commands

```bash
npm test                                          # All suites (TypeScript + Python + Rust)
npm run build --workspaces --if-present           # Build @dot/protocol, dot-hud & dot-web
npm run install:app                               # Build, Apple-sign & launch /Applications/Dot.app
```
