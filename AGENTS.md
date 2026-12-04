# AGENTS.md — Dot Engineering Rules & Architecture Invariants

## Project Identity
- Platform Name: **Dot**
- Mission: Cross-device, downloadable, voice-, hand-, and eye-controlled autonomous OS agent with a zero-obstruction "dot-size" floating HUD.
- Primary Targets: macOS, Windows, Linux (Tauri v2), and Android 8.0+ (Kotlin AccessibilityService + WindowManager).
- iOS Boundary: Never assume iOS allows third-party floating overlays or cross-app touch injection; keep iOS scoped to App Intents or external harnesses.

## Monorepo Layout (Strict Isolation)
- `apps/dot-hud/` — Thin Tauri v2 (Rust + TypeScript/CSS) floating dot overlay. Keep idle RAM < 35 MB. Never run Python ML inference inside this process.
- `services/dot-daemon/` — Local Python daemon (FastAPI / WebSocket JSON-RPC on `127.0.0.1:8765`) hosting audio, vision, fusion, and planning pipelines.
- `packages/dot-protocol/` — Shared JSON-RPC / WebSocket message schemas (Zod / Pydantic) for HUD state, gaze/hand events, and OS actions.
- `apps/dot-android/` — Kotlin Android AccessibilityService + WindowManager floating dot companion (Phase 4).

## Dot-Size Frontend & UI Invariants
- Aesthetic: Flat carbon surfaces (`#111315`), crisp 1px hairlines, cobalt active accents (`#1D4ED8`), WCAG AA+ contrast, zero generic glassmorphic bloat.
- Five-State Progressive Disclosure:
  1. `DORMANT`: 12px carbon dot snapped to the nearest screen edge, fully click-through outside the dot hitbox.
  2. `LISTENING`: 16px cobalt breathing ring + optional lightweight gaze target reticle.
  3. `ACTING`: Compact 180x36px pill showing live action verb, waveform, and instant stop button.
  4. `CONFIRM`: Minimal edge popover with Approve / Cancel for Tier 2 destructive actions.
  5. `INTERACT`: Compact 320x190px edge card for silent text input, rich replies, disambiguation chips, and Admin auth prompts.
- Window Composition Rule: Never create a full-monitor transparent window that rapidly toggles `set_ignore_cursor_events()` on Windows (causes DWM black-flash bugs per Tauri #15947). Keep the native window tightly bounded to the active dot/pill dimensions and resize only on state transition.

## Multimodal & Privacy Invariants
- Raw camera frames and continuous mic audio must stay 100% local on device.
- Adaptive Duty Cycling: Camera stays OFF or <= 5 FPS while `DORMANT`; burst to 30 FPS only when wake-word, hotkey, or palm-raise activates `LISTENING`.
- Barge-In: If VAD detects user speech while TTS is playing (or open-palm gesture while acting/speaking), immediately halt TTS playback, cancel in-flight LLM calls, and clear queued OS inputs. Do not abort silent `AgentLoop` execution on unverified empty background noise.
- Hybrid Grounding: Always query native OS Accessibility Trees first (AXUIElement / UIA / AT-SPI / Android AccessibilityService); use visual screen parsing (screenshot VLM / OmniParser / UI-TARS) alongside AX for canvas or unlabeled UIs.

## Deterministic Security Guardrails (Enforced Outside LLM)
- Admin Biometric Gate: Verify Admin voiceprint (`~/.dot/vault.enc`, AES-256-GCM backed by macOS Keychain) before dispatching spoken commands; use Touch ID / PIN fallback on uncertain scores.
- Tier 0 (Auto): Read-only UI tree inspection, scrolling, window focus, media control, Spotlight search.
- Tier 1 (Reversible): Typing into non-password fields, opening apps, browser search, system controls.
- Tier 2 (Mandatory Human Gate): File deletion, sending messages/emails, shell `sudo`/network writes, password fields, financial actions. Must transition HUD to `CONFIRM` and wait for explicit Admin approval (click, voice "confirm", or pinch-hold).
- Always bind a global hardware kill-switch hotkey (`Ctrl+Shift+Esc` / `Cmd+Shift+Esc`) to abort all active OS actions immediately.

## Verification & Workflow Rules
- Write unit tests before or alongside every new module and run the local test suite after every change.
- Never silently swallow OS permission errors (Accessibility, Screen Recording, Mic, Camera); surface clear onboarding prompts.
