# Dot — Cross-Platform Installation & Activation Guide

This guide covers downloading, installing, configuring, and activating **Dot (`v0.2.0`)** on **macOS (Apple Silicon & Intel)**, **Windows 10/11**, and **Linux**, plus architecture details on how Dot works under the hood.

---

## 1. How Dot Works (Architecture Overview)

Dot splits its UI and AI runtime into two strictly isolated local processes connected over `ws://127.0.0.1:8765/ws/hud`:

1. **`dot-hud` (Tauri v2 Native Overlay):**
   - Lightweight Rust + TypeScript floating window (`< 35 MB` idle RAM).
   - Never runs ML inference. Resizes strictly on state transitions (`DORMANT` → `LISTENING` → `ACTING` → `CONFIRM` → `INTERACT`) to avoid transparent-window flicker.
   - Binds global OS hotkeys (`CmdOrCtrl+Shift+Escape` kill-switch, `CmdOrCtrl+Shift+Space` text console).
2. **`dot-daemon` (Local Python 3.12 Service):**
   - Binds strictly to `127.0.0.1:8765` (never exposed on LAN).
   - **Audio Pipeline:** Local mic capture → Echo suppression → Silero VAD → Local STT (`mlx-whisper` Metal GPU on Apple Silicon, `faster-whisper` on Intel/Windows/Linux) → Admin Voiceprint Gate.
   - **Planner Cascade:** Routes text/AX steps through fast free endpoints (`Groq` / `Cerebras`), multimodal vision steps through `Gemini` / `Gemma 4` / `OpenRouter :free`, falls back to auto-discovered local servers (`Ollama`, `LM Studio`, `Jan`, `llama.cpp`), and finally to a built-in deterministic offline skill engine.
   - **Deterministic Safety Router:** Classifies every OS action into Tier 0 (auto), Tier 1 (reversible), or Tier 2 (mandatory human `CONFIRM`) *outside* the LLM.

---

## 2. Device-Specific Installation

### A. macOS (Apple Silicon M1–M5 & Intel)

**Prerequisites:** macOS 13+, Xcode Command Line Tools (`xcode-select --install`), Node.js 20+, Rust (if building HUD from source).

1. **Install via one-command script** (automatically detects Apple Silicon `arm64` for Metal `mlx-whisper` vs Intel `x86_64` for `faster-whisper`):
   ```zsh
   curl -fsSL https://raw.githubusercontent.com/adityakumar01127-ops/dot/main/scripts/install.sh | bash
   ```
   *(Or download `Dot_0.2.0_aarch64.dmg` / `Dot_0.2.0_x64.dmg` from GitHub Releases for the prebuilt HUD app, then run `install.sh` for the local daemon.)*

2. **Grant Required macOS Permissions** (*System Settings → Privacy & Security*):
   - **Microphone:** Toggle ON for your Terminal / IDE / Dot app (required for voice wake & STT).
   - **Accessibility:** Toggle ON (required for Quartz mouse clicks, typing, hotkeys, and reading the native AXUIElement tree).
   - **Screen Recording:** Toggle ON (required for visual screen grounding on canvas/unlabeled web UIs; Dot still works in text/AX mode without it).
   - **Optional Safari Boost:** In Safari, enable *Settings → Advanced → Show features for web developers*, then *Develop → Allow JavaScript from Apple Events* for instant DOM-level `"play the first video"` targeting.

3. **Launch Dot:**
   ```zsh
   cd ~/dot && ./scripts/start-dot.sh
   ```

---

### B. Windows 10 / 11 (`x86_64` — Public Beta)

**Prerequisites:** Windows 10/11 64-bit, Git, Node.js 20+, Rust (if building HUD from source), WebView2 Runtime (pre-installed on Windows 11).

1. **Install via PowerShell script:**
   ```powershell
   git clone https://github.com/adityakumar01127-ops/dot.git
   cd dot
   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
   ```
   *(Or download `Dot_0.2.0_x64-setup.exe` / `.msi` from GitHub Releases for the prebuilt HUD.)*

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
   *(Or download `Dot_0.2.0_amd64.AppImage` / `.deb` from GitHub Releases for the prebuilt HUD.)*

2. **Launch Dot:**
   ```bash
   cd ~/dot && ./scripts/start-dot.sh
   ```

---

### D. Mobile Platforms (Android & iOS)

- **Android 8.0+ (Phase 4 Roadmap — `apps/dot-android/`):** Uses native Kotlin `AccessibilityService` + `WindowManager` (`TYPE_APPLICATION_OVERLAY`) to provide the same edge-snapped floating dot and cross-app action routing.
- **iOS / iPadOS Boundary:** Apple iOS does not permit third-party system-wide floating overlays or cross-app touch injection. Future iOS support is strictly scoped to App Intents / Shortcuts integration.

---

## 3. Activating AI Brains (Zero-Cost Setup)

Edit `.env` in your Dot directory (created automatically from `.env.example`). Adding **Groq + Gemini** gives the best speed (`~600 ms` text/AX + multimodal vision):

```dotenv
# Recommended Free Combo (0 credit card required):
GROQ_API_KEY=gsk_...          # Fast text/AX lane (~600 ms) — https://console.groq.com/keys
GEMINI_API_KEY=AIza...        # Multimodal vision + Gemma 4 — https://aistudio.google.com/apikey
OPENROUTER_API_KEY=sk-or-...  # Optional :free vision fallback — https://openrouter.ai/settings/keys
```

**100% Offline Local AI Option:**
If you run **Ollama** (`http://127.0.0.1:11434`), **LM Studio** (`:1234`), **Jan** (`:1337`), or **llama.cpp** (`:8080`), Dot discovers it automatically with zero `.env` changes!

Check which AI brains are active at any time:
```bash
cd services/dot-daemon && uv run python -m dot_daemon.tools.free_ai
```

---

## 4. Activating Admin Voice Biometrics (Silent Shield)

Lock Dot so it only obeys **your** voice:

1. Run the 30-second enrollment tool:
   ```bash
   cd services/dot-daemon && uv run python -m dot_daemon.tools.enroll_admin
   ```
   *(Or say **"Hey Dot, enroll my voice"** while Dot is running.)*
2. Speak 3 short phrases naturally. Your 256-d voiceprint is encrypted with AES-256-GCM at `~/.dot/vault.enc` (key stored in OS Keychain).
3. **Result:** Strangers are silently ignored with a locked badge (`Silent Shield`); uncertain noisy scores prompt Touch ID or your Admin PIN.

---

## 5. Building Distributable Installers Locally or via GitHub Releases

- **Automated Multi-OS GitHub Releases:** Push a version tag (`git tag v0.2.0 && git push origin v0.2.0`) to trigger `.github/workflows/release.yml`, which builds `.dmg` (macOS arm64 & x64), `.exe`/`.msi` (Windows), and `.AppImage`/`.deb` (Linux) and attaches them to a draft GitHub Release.
- **Local Native Bundle Build:**
  ```bash
  npm run tauri --workspace apps/dot-hud -- build
  ```

---

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| HUD dot shows disconnected / red | Ensure `dot-daemon` is running on `http://127.0.0.1:8765/health`. |
| Dot says *"Screen Recording permission missing"* on macOS | Open *System Settings → Privacy & Security → Screen Recording*, enable your terminal/Dot app, and restart Dot. |
| `"Hey Dot"` not waking while `DORMANT` | Verify your mic is selected in OS sound settings and test with `uv run python -m dot_daemon.tools.mic_smoke`. |
| Emergency stop needed | Press `Cmd+Shift+Esc` (macOS) or `Ctrl+Shift+Esc` (Windows/Linux), or say `"Stop"` / `"Ruko"`. |
