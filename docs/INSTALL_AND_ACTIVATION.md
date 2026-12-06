# Dot — Cross-Platform Installation & Activation Guide (`v0.4.0`)

This guide covers downloading, installing, configuring, and activating **Dot (`v0.4.0`)** on **macOS (Apple Silicon & Intel)**, **Windows 10/11**, and **Linux**, plus architecture details and troubleshooting.

---

## 1. How Dot Works (Architecture Overview)

Dot splits its UI and AI runtime into two strictly isolated local processes connected over `ws://127.0.0.1:8765/ws/hud`:

1. **`dot-hud` (Tauri v2 Native Overlay + Dot Studio):**
   - Lightweight Rust + TypeScript floating window (`< 35 MB` idle RAM) + menu-bar tray icon + embedded **Dot Studio** control center.
   - Never runs ML inference. Resizes strictly on state transitions (`DORMANT` → `LISTENING` → `ACTING` → `CONFIRM` → `INTERACT`).
   - Supervises `dot-daemon` automatically when launched as `/Applications/Dot.app` (no terminal window required).
   - Binds global OS hotkeys (`CmdOrCtrl+Shift+Escape` kill-switch, `CmdOrCtrl+Shift+Space` text console).
2. **`dot-daemon` (Local Python 3.12 Service):**
   - Binds strictly to `127.0.0.1:8765` (never exposed on LAN).
   - **Audio Pipeline:** Local mic capture → Echo suppression → Silero VAD → Local STT (`mlx-whisper` Metal GPU on Apple Silicon, `faster-whisper` on Intel/Windows/Linux) → Admin Voiceprint Gate.
   - **Human Generative Voice:** Default **Gemini 3.8 Generative TTS** (`Kore`, `Puck`, `Aoede`, `Zephyr`) + optional **ElevenLabs Flash v2.5** (`Aria`, `Adam`), with automatic fallback to `Edge Neural` → `Kokoro-82M` → `macOS say`.
   - **Multitasking & Native Tools:** Concurrent `TaskScheduler` + persistent `BlackboardStore`, headless `web.search` / `web.fetch`, native `.pptx` / `.docx` / `.xlsx` / `.pdf` creators, `file.read` / `file.write` / `file.search`, `app.quit`, and macOS Notes/Mail/Reminders/Calendar/Finder bridges.
   - **Planner Cascade:** Routes text/AX steps through fast free endpoints (`Groq` / `Cerebras`), multimodal vision steps through `Gemini` / `Gemma 4` / `OpenRouter :free`, falls back to auto-discovered local servers (`Ollama`, `LM Studio`, `Jan`, `llama.cpp`), and finally to a built-in deterministic offline skill engine.
   - **Deterministic Safety Router:** Classifies every OS action into Tier 0 (auto), Tier 1 (reversible), or Tier 2 (mandatory human `CONFIRM`) *outside* the LLM.

---

## 2. Device-Specific Installation

### A. macOS (Apple Silicon M1–M5 & Intel)

**Prerequisites:** macOS 13+, Xcode Command Line Tools (`xcode-select --install`), Node.js 20+, Rust (only if building HUD from source).

1. **Install via one-command script** (auto-detects Apple Silicon `arm64` for Metal `mlx-whisper` vs Intel `x86_64` for `faster-whisper`):
   ```zsh
   curl -fsSL https://raw.githubusercontent.com/adityakumar01127-ops/dot/main/scripts/install.sh | bash
   ```
   *(Or download `Dot_0.4.0_aarch64.dmg` / `Dot_0.4.0_x64.dmg` from GitHub Releases for the prebuilt HUD app, then run `install.sh` for the local daemon.)*

2. **Build & Install Standalone Signed `Dot.app` (Recommended on macOS):**
   ```zsh
   cd ~/dot && npm run install:app
   ```
   This automatically signs `/Applications/Dot.app` with your macOS Keychain code-signing identity (preserving TCC permissions across future rebuilds) and launches Dot directly from `/Applications` with zero terminal window.

3. **Grant Required macOS Permissions** (via **Dot Studio → 2. OS Permissions** or *System Settings → Privacy & Security*):
   - **Accessibility:** Toggle ON for **Dot** (required for Quartz mouse clicks, typing, hotkeys, and reading the native AXUIElement tree).
   - **Screen Recording:** Toggle ON for **Dot** (required for visual screen grounding on browsers, canvas apps, and iPhone Mirroring).
   - **Microphone:** Toggle ON for **Dot** (required for local on-device voice wake & STT).
   - **Optional Safari Boost:** In Safari, enable *Settings → Advanced → Show features for web developers*, then *Develop → Allow JavaScript from Apple Events* for instant DOM-level targeting.

4. **Enable Auto-Start on Login:**
   - Open **Dot Studio** (menu bar icon → *Open Dot Studio*) → **5. Playbooks & Prefs** → toggle **Auto-Start on Login** ON.

---

### B. Windows 10 / 11 (`x86_64` — Public Beta)

**Prerequisites:** Windows 10/11 64-bit, Git, Node.js 20+, Rust (if building HUD from source), WebView2 Runtime (pre-installed on Windows 11).

1. **Install via PowerShell script:**
   ```powershell
   git clone https://github.com/adityakumar01127-ops/dot.git
   cd dot
   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
   ```
   *(Or download `Dot_0.4.0_x64-setup.exe` / `.msi` from GitHub Releases for the prebuilt HUD.)*

2. **Windows Permissions:**
   - Ensure **Microphone access for desktop apps** is enabled in *Settings → Privacy & security → Microphone*.
   - Allow `dot-daemon` local loopback (`127.0.0.1:8765`) if Windows Defender prompts.

3. **Launch Dot:**
   ```powershell
   .\scripts\start-dot.ps1
   ```

---

### C. Linux (`x86_64` — Public Beta)

**Prerequisites (Ubuntu / Debian):**
```bash
sudo apt-get update
sudo apt-get install -y git curl libportaudio2 xdotool libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf
```

1. **Install via shell script:**
   ```bash
   curl -fsSL https://raw.githubusercontent.com/adityakumar01127-ops/dot/main/scripts/install.sh | bash
   ```
   *(Or download `Dot_0.4.0_amd64.AppImage` / `.deb` from GitHub Releases for the prebuilt HUD.)*

2. **Launch Dot:**
   ```bash
   cd ~/dot && ./scripts/start-dot.sh
   ```

---

### D. Mobile Platforms (Android & iOS)

- **Android 8.0+ (`apps/dot-android/`):** Native Kotlin `AccessibilityService` + `WindowManager` (`TYPE_APPLICATION_OVERLAY`) floating dot APK (`Dot-Android.apk` on GitHub Releases).
- **iOS / iPadOS (`apps/dot-ios/`):** SwiftUI companion with Dynamic Island Live Activity, Siri `"Ask Dot"` App Intent, and Action Button (Apple iOS does not permit third-party system-wide floating overlays or cross-app touch injection).

---

## 3. Activating AI Brains & Human Voice (Dot Studio or `.env`)

Open **Dot Studio → 3. AI Brains & Keys** (or edit `.env` directly). Adding **Groq + Gemini** gives the best speed (`~600 ms` text/AX + multimodal vision + **Gemini 3.8 Generative Human TTS**):

```dotenv
# Recommended Free Combo (0 credit card required):
GROQ_API_KEY=gsk_...          # Fast text/AX lane (~600 ms) — https://console.groq.com/keys
GEMINI_API_KEY=AIza...        # Multimodal vision + Gemini 3.8 Human Voice — https://aistudio.google.com/apikey
OPENROUTER_API_KEY=sk-or-...  # Optional :free vision fallback — https://openrouter.ai/settings/keys
ELEVENLABS_API_KEY=sk_...     # Optional native ElevenLabs Flash v2.5 voice — https://elevenlabs.io/app/settings/api-keys
```

**Choosing Dot's Voice:**
- Open **Dot Studio → 5. Playbooks & Prefs → Human Generative Voice**, select **Gemini 3.8 Kore / Puck / Aoede / Zephyr** (or **ElevenLabs Aria / Adam**), and click **🔊 Test**.

**100% Offline Local AI Option:**
If you run **Ollama** (`http://127.0.0.1:11434`), **LM Studio** (`:1234`), **Jan** (`:1337`), or **llama.cpp** (`:8080`), Dot discovers it automatically with zero `.env` changes.

Check active AI providers anytime:
```bash
cd services/dot-daemon && uv run python -m dot_daemon.tools.free_ai
```

---

## 4. Activating Admin Voice Biometrics (Silent Shield)

Lock Dot so it only obeys **your** voice:

1. Open **Dot Studio → 4. Voice Lock & Admins** (or run `cd services/dot-daemon && uv run python -m dot_daemon.tools.enroll_admin`).
2. Speak 3 short phrases naturally. Your 256-d voiceprint is encrypted with AES-256-GCM at `~/.dot/vault.enc` (key stored in OS Keychain).
3. **Result:** Strangers are silently ignored with a locked badge (`Silent Shield`); uncertain noisy scores prompt Touch ID or your Admin PIN.

---

## 5. Building Distributable Installers Locally or via GitHub Releases

- **Automated Multi-OS GitHub Releases:** Push a version tag (`git tag v0.4.0 && git push origin v0.4.0`) to trigger `.github/workflows/release.yml`, which builds `.dmg` (macOS arm64 & x64), `.exe`/`.msi` (Windows), `.AppImage`/`.deb` (Linux), and `Dot-Android.apk`.
- **Local Signed macOS `.app` Build:**
  ```bash
  npm run install:app
  ```

---

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| HUD dot shows disconnected / red | Click **Start** in Dot Studio, or verify `http://127.0.0.1:8765/health`. |
| macOS Accessibility or Screen Recording shows `Check / Grant` even though the toggle looks ON | macOS TCC can cache an older binary signature after an update. In *System Settings → Privacy & Security*, select **Dot**, click **`−`** to remove it, click **`+`** to re-add `/Applications/Dot.app`, and click **Restart Daemon**. Use `npm run install:app` for signed rebuilds so macOS preserves permissions automatically. |
| `"Hey Dot"` not waking while `DORMANT` | Verify your mic is selected in OS sound settings and test with `uv run python -m dot_daemon.tools.mic_smoke`. |
| Emergency stop needed | Press `Cmd+Shift+Esc` (macOS) or `Ctrl+Shift+Esc` (Windows/Linux), or say `"Stop"` / `"Ruko"`. |
