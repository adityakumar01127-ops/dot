# AGENTS.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## Project Context & Commands

- **Tech Stack:** Tauri v2 (Rust + TypeScript + Vite), Python 3.12 (`uv`, FastAPI, Pydantic, `google-genai`, `httpx`, `edge-tts`, `mlx-whisper`/`faster-whisper`, `silero-vad`, `kokoro`, `python-pptx`, `python-docx`, `openpyxl`, `pypdf`), Zod (`@dot/protocol`), Chrome/Edge MV3 JS extension, Kotlin (Android), SwiftUI (iOS).
- **Key Directories:**
  - `apps/dot-hud/` — Tauri v2 floating dot overlay + Dot Studio UI (`src/`, `src-tauri/`).
  - `services/dot-daemon/` — Local Python daemon on `127.0.0.1:8765` (voice pipeline, multimodal planner, OS control, TaskScheduler, Blackboard, AES-256-GCM vault).
  - `packages/dot-protocol/` — Shared JSON-RPC message schemas (TypeScript Zod + Python Pydantic).
  - `apps/dot-browser-ext/` — Optional MV3 WebSocket DOM bridge extension (`/ws/browser`).
  - `apps/dot-web/` — Vite download/docs web portal.
  - `apps/dot-android/` & `apps/dot-ios/` — Mobile companion packages.
- **Exact Build, Typecheck & Test Commands:**
  - All tests: `npm test`
  - TypeScript tests: `npm run test:ts` (`vitest run`)
  - Python tests: `npm run test:py` (`cd services/dot-daemon && uv run pytest -q`)
  - Rust tests: `npm run test:rs` (`cd apps/dot-hud/src-tauri && cargo test`)
  - Typecheck protocol: `npm run typecheck --workspace packages/dot-protocol`
  - Build web & HUD frontends: `npm run build --workspaces --if-present` (`tsc --noEmit && vite build`)
  - Build standalone macOS `.app` (auto-signed for stable TCC permissions): `npm run build:app` (or `npm run install:app` to install & launch `/Applications/Dot.app`)
  - Local dev: `npm run dev:dot`, `npm run dev:daemon`, `npm run dev:web`

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## Dot Engineering Rules & Architecture Invariants

### Project Identity
- Platform Name: **Dot**
- Mission: Cross-device, downloadable, voice-, hand-, and eye-controlled autonomous OS agent with a zero-obstruction "dot-size" floating HUD.
- Primary Targets: macOS, Windows, Linux (Tauri v2), and Android 8.0+ (Kotlin AccessibilityService + WindowManager).
- iOS Boundary: Never assume iOS allows third-party floating overlays or cross-app touch injection; keep iOS scoped to App Intents or external harnesses.

### Monorepo Layout (Strict Isolation)
- `apps/dot-hud/` — Thin Tauri v2 (Rust + TypeScript/CSS) floating dot overlay. Keep idle RAM < 35 MB. Never run Python ML inference inside this process.
- `services/dot-daemon/` — Local Python daemon (FastAPI / WebSocket JSON-RPC on `127.0.0.1:8765`) hosting audio, vision, fusion, and planning pipelines.
- `packages/dot-protocol/` — Shared JSON-RPC / WebSocket message schemas (Zod / Pydantic) for HUD state, gaze/hand events, and OS actions.
- `apps/dot-android/` — Kotlin Android AccessibilityService + WindowManager floating dot companion (Phase 4).

### Dot-Size Frontend & UI Invariants
- Aesthetic: Flat carbon surfaces (`#111315`), crisp 1px hairlines, cobalt active accents (`#1D4ED8`), WCAG AA+ contrast, zero generic glassmorphic bloat.
- Five-State Progressive Disclosure:
  1. `DORMANT`: 12px carbon dot snapped to the nearest screen edge, fully click-through outside the dot hitbox.
  2. `LISTENING`: 16px cobalt breathing ring + optional lightweight gaze target reticle.
  3. `ACTING`: Compact 180x36px pill showing live action verb, waveform, and instant stop button.
  4. `CONFIRM`: Minimal edge popover with Approve / Cancel for Tier 2 destructive actions.
  5. `INTERACT`: Compact 320x190px edge card for silent text input, rich replies, disambiguation chips, and Admin auth prompts.
- Window Composition Rule: Never create a full-monitor transparent window that rapidly toggles `set_ignore_cursor_events()` on Windows (causes DWM black-flash bugs per Tauri #15947). Keep the native window tightly bounded to the active dot/pill dimensions and resize only on state transition.

### Multimodal & Privacy Invariants
- Raw camera frames and continuous mic audio must stay 100% local on device.
- Adaptive Duty Cycling: Camera stays OFF or <= 5 FPS while `DORMANT`; burst to 30 FPS only when wake-word, hotkey, or palm-raise activates `LISTENING`.
- Barge-In: If VAD detects user speech while TTS is playing (or open-palm gesture while acting/speaking), immediately halt TTS playback, cancel in-flight LLM calls, and clear queued OS inputs. Do not abort silent `AgentLoop` execution on unverified empty background noise.
- Hybrid Grounding: Always query native OS Accessibility Trees first (AXUIElement / UIA / AT-SPI / Android AccessibilityService); use visual screen parsing (screenshot VLM / OmniParser / UI-TARS) alongside AX for canvas or unlabeled UIs.

### Deterministic Security Guardrails (Enforced Outside LLM)
- Admin Biometric Gate: Verify Admin voiceprint (`~/.dot/vault.enc`, AES-256-GCM backed by macOS Keychain) before dispatching spoken commands; use Touch ID / PIN fallback on uncertain scores.
- Tier 0 (Auto): Read-only UI tree inspection, scrolling, window focus, media control, Spotlight search.
- Tier 1 (Reversible): Typing into non-password fields, opening apps, browser search, system controls.
- Tier 2 (Mandatory Human Gate): File deletion, sending messages/emails, shell `sudo`/network writes, password fields, financial actions. Must transition HUD to `CONFIRM` and wait for explicit Admin approval (click, voice "confirm", or pinch-hold).
- Always bind a global hardware kill-switch hotkey (`Ctrl+Shift+Esc` / `Cmd+Shift+Esc`) to abort all active OS actions immediately.

### Verification & Workflow Rules
- Write unit tests before or alongside every new module and run the local test suite after every change.
- Never silently swallow OS permission errors (Accessibility, Screen Recording, Mic, Camera); surface clear onboarding prompts.
