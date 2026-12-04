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
const RELEASES_URL = `https://github.com/${REPO}/releases/latest`;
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
      "Run the installer above (auto-detects Apple Silicon Metal mlx-whisper vs Intel faster-whisper).",
      "Add at least one free AI key (GROQ_API_KEY, GEMINI_API_KEY, or OPENROUTER_API_KEY) to ~/dot/.env — or run Ollama locally.",
      "Enable Microphone, Accessibility, and Screen Recording in System Settings → Privacy & Security.",
      "Launch with ./scripts/start-dot.sh and press Cmd+Shift+Esc anytime for the hardware kill-switch.",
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
    subtitle: "Phase 4 companion app: native Kotlin AccessibilityService + WindowManager floating dot overlay.",
    badgeText: "PHASE 4 • EARLY ACCESS",
    badgeClass: "badge-roadmap",
    packages: [
      {
        title: "Android Companion APK (Phase 4)",
        meta: "Kotlin AccessibilityService + WindowManager floating dot (arm64-v8a)",
        ctaLabel: "Track Android Release on GitHub ↗",
        href: RELEASES_URL,
      },
    ],
    commandLabel: "Stay updated / follow Android companion progress:",
    command: `git clone https://github.com/${REPO}.git`,
    steps: [
      "Android 8.0+ permits native floating overlays (TYPE_APPLICATION_OVERLAY) and AccessibilityService touch/UI-tree automation.",
      "The Kotlin companion app (apps/dot-android/) will connect to the same shared @dot/protocol JSON-RPC schema and Tier 0/1/2 safety gate.",
      "Watch GitHub Releases to download the signed .apk as soon as Phase 4 drops.",
    ],
  },
  ios: {
    id: "ios",
    name: "Apple iPhone & iPad (iOS / iPadOS)",
    subtitle: "Platform-compliant Apple Shortcuts & App Intents companion (respects Apple iOS sandbox boundaries).",
    badgeText: "SHORTCUTS / APP INTENTS",
    badgeClass: "badge-roadmap",
    packages: [
      {
        title: "iOS / iPadOS Companion Guide",
        meta: "Trigger Dot workflows via Siri & Apple Shortcuts without unsupported overlays",
        ctaLabel: "Read iOS Boundary & Setup Docs ↗",
        href: DOCS_URL,
      },
    ],
    commandLabel: "Why iOS uses App Intents instead of a floating dot:",
    command: "iOS prohibits third-party system-wide floating overlays and cross-app touch injection.",
    steps: [
      "Unlike macOS, Windows, Linux, and Android, Apple iOS does not allow third-party apps to draw system-wide overlays or inject touches into other apps.",
      "Dot stays 100% compliant with Apple's platform model: iPhone & iPad integration is scoped to native Apple Shortcuts / App Intents.",
      "For full floating-dot autonomous OS control on Apple hardware, use Dot on macOS (Apple Silicon or Intel).",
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
    const resp = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
      headers: { Accept: "application/vnd.github+json" },
    });
    if (!resp.ok) return;
    const data: { tag_name?: string; assets?: Array<{ name: string; browser_download_url: string }> } =
      await resp.json();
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
