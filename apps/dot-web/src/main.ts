type DeviceId = "macos" | "windows" | "linux" | "android" | "ios";
type HudState = "DORMANT" | "LISTENING" | "ACTING" | "CONFIRM" | "INTERACT";

interface PackageItem {
  title: string;
  meta: string;
  ctaLabel: string;
  href: string;
  assetMatch?: RegExp;
}

interface DeviceConfig {
  id: DeviceId;
  name: string;
  subtitle: string;
  badgeText: string;
  badgeClass: string;
  packages: PackageItem[];
  commandLabel: string;
  command: string;
  steps: string[];
}

const REPO = "adityakumar01127-ops/dot";
const RELEASES_URL = `https://github.com/${REPO}/releases`;
const DOCS_URL = `https://github.com/${REPO}/blob/main/docs/INSTALL_AND_ACTIVATION.md`;

const DEVICES: Record<DeviceId, DeviceConfig> = {
  macos: {
    id: "macos",
    name: "macOS (Apple Silicon M1–M5 & Intel)",
    subtitle: "Full native control: Metal MLX Whisper STT, Quartz clicks & typing, AXUIElement UI tree, Touch ID.",
    badgeText: "FULL NATIVE",
    badgeClass: "badge-native",
    packages: [
      {
        title: "macOS Apple Silicon (.dmg)",
        meta: "M1, M2, M3, M4, M5 Macs (aarch64)",
        ctaLabel: "Download Apple Silicon .dmg",
        href: RELEASES_URL,
        assetMatch: /aarch64\.dmg$/i,
      },
      {
        title: "macOS Intel (.dmg)",
        meta: "Intel-based MacBook / iMac (x86_64)",
        ctaLabel: "Download Intel .dmg",
        href: RELEASES_URL,
        assetMatch: /x64\.dmg$/i,
      },
    ],
    commandLabel: "One-command daemon + HUD installer (macOS Terminal):",
    command: `curl -fsSL https://raw.githubusercontent.com/${REPO}/main/scripts/install.sh | bash`,
    steps: [
      "Download the .dmg above (or run the one-command installer) — auto-detects Apple Silicon Metal mlx-whisper vs Intel faster-whisper.",
      "Open Dot Studio (menu bar icon → Open Dot Studio) and add at least one free AI key (Groq / Gemini / OpenRouter), or run Ollama locally.",
      "Grant Accessibility, Screen Recording, and Microphone in Dot Studio → 2. OS Permissions, then click Restart Daemon.",
      "Enable Auto-Start on Login in Dot Studio → 5. Playbooks & Prefs and press Cmd+Shift+Esc anytime for the hardware kill-switch.",
    ],
  },
  windows: {
    id: "windows",
    name: "Windows 10 / 11 PC & Laptop (x64)",
    subtitle: "Floating Tauri v2 HUD, local Faster-Whisper voice STT, app/URL/web search, and global hotkeys.",
    badgeText: "PUBLIC BETA",
    badgeClass: "badge-beta",
    packages: [
      {
        title: "Windows Installer (.exe)",
        meta: "NSIS setup for Windows 10 & 11 (x64)",
        ctaLabel: "Download Windows .exe",
        href: RELEASES_URL,
        assetMatch: /x64-setup\.exe$/i,
      },
      {
        title: "Windows MSI Package (.msi)",
        meta: "Enterprise / standard MSI installer (x64)",
        ctaLabel: "Download Windows .msi",
        href: RELEASES_URL,
        assetMatch: /x64.*\.msi$/i,
      },
    ],
    commandLabel: "PowerShell setup command (Windows 10/11):",
    command: `git clone https://github.com/${REPO}.git; cd dot; powershell -ExecutionPolicy Bypass -File .\\scripts\\install.ps1`,
    steps: [
      "Run the PowerShell installer above to install uv, Python 3.12 voice daemon, and workspace packages.",
      "Add GROQ_API_KEY / GEMINI_API_KEY to .env (or start Ollama locally).",
      "Allow Microphone access for desktop apps in Windows Privacy Settings.",
      "Start Dot with .\\scripts\\start-dot.ps1 (Ctrl+Shift+Esc kill-switch, Ctrl+Shift+Space text console).",
    ],
  },
  linux: {
    id: "linux",
    name: "Linux PC & Laptop (x64)",
    subtitle: "Tauri v2 floating dot HUD, local Faster-Whisper STT + Silero VAD, and xdg-open OS control.",
    badgeText: "PUBLIC BETA",
    badgeClass: "badge-beta",
    packages: [
      {
        title: "Linux AppImage (.AppImage)",
        meta: "Portable binary for Ubuntu, Fedora, Arch (x64)",
        ctaLabel: "Download .AppImage",
        href: RELEASES_URL,
        assetMatch: /\.AppImage$/i,
      },
      {
        title: "Debian / Ubuntu Package (.deb)",
        meta: "APT-compatible package (amd64)",
        ctaLabel: "Download .deb",
        href: RELEASES_URL,
        assetMatch: /\.deb$/i,
      },
    ],
    commandLabel: "Linux setup command (Ubuntu / Debian):",
    command: `sudo apt-get install -y libportaudio2 xdotool && curl -fsSL https://raw.githubusercontent.com/${REPO}/main/scripts/install.sh | bash`,
    steps: [
      "Install PortAudio & xdotool, then run the device-aware installer script above.",
      "Add a free AI key in ~/dot/.env (or run Ollama / llama.cpp locally).",
      "Launch with ./scripts/start-dot.sh (Ctrl+Shift+Esc kill-switch, Ctrl+Shift+Space console).",
    ],
  },
  android: {
    id: "android",
    name: "Android Phones & Tablets (Android 8.0+)",
    subtitle: "Native Kotlin APK with 12px edge-snapped floating dot, AccessibilityService UI control, on-device voice STT, and Tier 2 safety gate.",
    badgeText: "ANDROID APK • BETA",
    badgeClass: "badge-beta",
    packages: [
      {
        title: "Dot Android Companion (.apk)",
        meta: "Android 8.0+ (arm64 / universal APK, built-in 3-tap setup wizard)",
        ctaLabel: "Download Dot-Android.apk",
        href: RELEASES_URL,
        assetMatch: /\.apk$/i,
      },
    ],
    commandLabel: "Or build locally from source (Android Studio / Gradle):",
    command: `git clone https://github.com/${REPO}.git && cd dot/apps/dot-android && gradle assembleRelease`,
    steps: [
      "Download Dot-Android.apk above and tap to install (allow 'Install unknown apps' for your browser if prompted).",
      "Open Dot → Tap '1. Allow Floating Dot Overlay' and toggle Dot ON.",
      "Tap '2. Enable Dot Accessibility Service' → Installed Apps → Dot → ON.",
      "Tap '3. Allow Microphone Permission' → Tap 'Activate Floating Dot Now'. Tap the edge dot anytime and say 'Watch MrBeast recent video' or 'Open WhatsApp'!",
    ],
  },
  ios: {
    id: "ios",
    name: "Apple iPhone & iPad (iOS 17+ / iPadOS)",
    subtitle: "Native SwiftUI companion (apps/dot-ios/) with Dynamic Island Live Activity, Siri App Intents, Action Button, plus Safari PWA & macOS iPhone Mirroring.",
    badgeText: "SWIFTUI • DYNAMIC ISLAND",
    badgeClass: "badge-beta",
    packages: [
      {
        title: "Dot iOS SwiftUI App (apps/dot-ios)",
        meta: "Dynamic Island Live Activity + Siri 'Ask Dot' + Action Button (Xcode / TestFlight)",
        ctaLabel: "View iOS Xcode & TestFlight Setup ↗",
        href: `https://github.com/${REPO}/tree/main/apps/dot-ios`,
      },
      {
        title: "Control Your iPhone Hands-Free via macOS",
        meta: "Already works today: Dot on macOS visually navigates your mirrored iPhone via iPhone Mirroring",
        ctaLabel: "Download Dot for macOS",
        href: RELEASES_URL,
        assetMatch: /aarch64\.dmg$/i,
      },
    ],
    commandLabel: "Build & install Dot on your iPhone (Zero dependencies — just Xcode):",
    command: `git clone https://github.com/${REPO}.git && open dot/apps/dot-ios/DotIOS.swiftpm`,
    steps: [
      "Run the command above to open DotIOS.swiftpm directly in Xcode (no Homebrew or extra tools needed).",
      "Select your Apple ID (free Personal Team) under Signing & Capabilities, connect your iPhone, and press Run (Cmd+R).",
      "Say 'Hey Siri, Ask Dot' or map the 'Ask Dot' App Intent to your iPhone Action Button!",
    ],
  },
};

const HUD_STATES: Record<HudState, { html: string; caption: string }> = {
  DORMANT: {
    html: `<div class="sim-dot" title="Dormant 12px dot"></div>`,
    caption: "12px flat carbon dot snapped to the nearest screen edge. Fully click-through outside the dot hitbox.",
  },
  LISTENING: {
    html: `<div class="sim-ring" title="Listening"></div>`,
    caption: "16px cobalt breathing ring activated by “Hey Dot” / “Suno Dot”, hotkey, or clicking the dot.",
  },
  ACTING: {
    html: `<div class="sim-pill"><span class="sim-wave"><i></i><i></i><i></i><i></i></span><span>Searching Godzilla on YouTube</span><button class="sim-stop" type="button">■</button></div>`,
    caption: "Compact 200×48px pill showing live action verb, smooth waveform, and instant 1-click stop button.",
  },
  CONFIRM: {
    html: `<div class="sim-confirm"><strong>Confirm Tier 2 Action</strong><div style="color:#9ca3af;margin-top:4px;">Delete ~/Desktop/dot-demo.txt?</div><div class="sim-confirm-row"><span class="copy-btn">Cancel</span><span class="btn btn-primary" style="padding:4px 10px;font-size:11px;">Approve</span></div></div>`,
    caption: "Mandatory human gate for destructive actions (delete, send, shell sudo, passwords). Voice or click approval.",
  },
  INTERACT: {
    html: `<div class="sim-interact"><div style="display:flex;justify-content:space-between;margin-bottom:6px;"><strong>Dot Console</strong><span style="color:#9ca3af;">×</span></div><div style="color:#9ca3af;">Found 2 matching files. Which one should I open?</div><div class="sim-chips"><span class="sim-chip">Open Report.pdf</span><span class="sim-chip">Reveal in Finder</span></div></div>`,
    caption: "Compact 320×190px edge card for silent typed commands, clickable disambiguation chips, and Admin PIN/Touch ID.",
  },
};

function detectDevice(): DeviceId {
  const ua = navigator.userAgent.toLowerCase();
  if (/iphone|ipad|ipod/.test(ua)) return "ios";
  if (/android/.test(ua)) return "android";
  if (/win/.test(ua)) return "windows";
  if (/mac/.test(ua)) return "macos";
  if (/linux/.test(ua)) return "linux";
  return "macos";
}

function renderHudState(state: HudState) {
  const canvas = document.getElementById("hud-preview-canvas");
  const caption = document.getElementById("hud-state-caption");
  if (!canvas || !caption) return;
  canvas.innerHTML = HUD_STATES[state].html;
  caption.textContent = HUD_STATES[state].caption;
  document.querySelectorAll<HTMLButtonElement>(".state-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.state === state);
  });
}

function renderDevicePanel(id: DeviceId) {
  const cfg = DEVICES[id];
  const panel = document.getElementById("device-panel");
  if (!panel) return;

  document.querySelectorAll<HTMLButtonElement>(".device-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.device === id);
  });

  const pkgHtml = cfg.packages
    .map(
      (p) => `
      <div class="pkg-card">
        <div>
          <div class="pkg-title">${p.title}</div>
          <div class="pkg-meta">${p.meta}</div>
        </div>
        <a class="btn btn-primary" href="${p.href}" target="_blank" rel="noreferrer">${p.ctaLabel}</a>
      </div>`
    )
    .join("");

  const stepsHtml = cfg.steps.map((s) => `<li>${s}</li>`).join("");

  panel.innerHTML = `
    <div class="panel-header">
      <div>
        <h3>${cfg.name}</h3>
        <p>${cfg.subtitle}</p>
      </div>
      <span class="badge ${cfg.badgeClass}">${cfg.badgeText}</span>
    </div>
    <div class="pkg-grid">${pkgHtml}</div>
    <p style="font-size:13px;color:#9ca3af;margin:0 0 8px;">${cfg.commandLabel}</p>
    <div class="code-box">
      <pre>${cfg.command}</pre>
      <button class="copy-btn" type="button" id="copy-cmd-btn">Copy</button>
    </div>
    <ol class="clean-list">${stepsHtml}</ol>
  `;

  const copyBtn = document.getElementById("copy-cmd-btn");
  copyBtn?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(cfg.command);
      copyBtn.textContent = "Copied ✓";
      setTimeout(() => (copyBtn.textContent = "Copy"), 1800);
    } catch {
      copyBtn.textContent = "Copy failed";
    }
  });
}

async function hydrateLatestReleaseLinks(activeDevice: DeviceId) {
  try {
    type GhRelease = { tag_name?: string; assets?: Array<{ name: string; browser_download_url: string }> };
    let data: GhRelease | null = null;
    const latestResp = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
      headers: { Accept: "application/vnd.github+json" },
    });
    if (latestResp.ok) {
      data = await latestResp.json();
    } else {
      // GitHub /releases/latest ignores prereleases; fall back to newest public release
      const listResp = await fetch(`https://api.github.com/repos/${REPO}/releases?per_page=1`, {
        headers: { Accept: "application/vnd.github+json" },
      });
      if (listResp.ok) {
        const arr: GhRelease[] = await listResp.json();
        data = arr[0] ?? null;
      }
    }
    if (!data) return;
    if (data.tag_name) {
      const pill = document.getElementById("release-version");
      if (pill) pill.textContent = data.tag_name;
    }
    const assets = data.assets ?? [];
    for (const dev of Object.values(DEVICES)) {
      for (const pkg of dev.packages) {
        if (!pkg.assetMatch) continue;
        const hit = assets.find((a) => pkg.assetMatch!.test(a.name));
        if (hit) pkg.href = hit.browser_download_url;
      }
    }
    renderDevicePanel(activeDevice);
  } catch {
    // Gracefully keep GitHub Releases URL fallback
  }
}

function init() {
  let currentDevice = detectDevice();

  const note = document.getElementById("detected-os-note");
  const heroBtn = document.getElementById("hero-download-btn");
  if (note) note.textContent = `Detected device: ${DEVICES[currentDevice].name}`;
  if (heroBtn) heroBtn.textContent = `Download for ${DEVICES[currentDevice].name.split(" (")[0]}`;

  renderHudState("DORMANT");
  renderDevicePanel(currentDevice);

  document.querySelectorAll<HTMLButtonElement>(".state-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const st = btn.dataset.state as HudState | undefined;
      if (st) renderHudState(st);
    });
  });

  document.querySelectorAll<HTMLButtonElement>(".device-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dev = btn.dataset.device as DeviceId | undefined;
      if (dev) {
        currentDevice = dev;
        renderDevicePanel(dev);
      }
    });
  });

  void hydrateLatestReleaseLinks(currentDevice);
}

init();
