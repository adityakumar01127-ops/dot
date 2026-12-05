import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

interface KeyStatus {
  name: string;
  configured: boolean;
  preview: string;
}

interface EnvStatus {
  os: string;
  arch: string;
  repo_root: string;
  uv_installed: boolean;
  venv_ready: boolean;
  env_exists: boolean;
  daemon_running: boolean;
  keys: KeyStatus[];
}

interface DaemonStatus {
  ok: boolean;
  version: string;
  state: string;
  adapter: string;
  permissions: Record<string, boolean | string>;
  clients: number;
  voice_enrolled: boolean;
  stt_model: string;
  recent_events: Array<Record<string, unknown>>;
}

const DAEMON_BASE = "http://127.0.0.1:8765";

const logEl = document.getElementById("studio-log")!;
const daemonInd = document.getElementById("daemon-ind")!;
const daemonLabel = document.getElementById("daemon-label")!;

function appendLog(line: string) {
  const cur = logEl.textContent ?? "";
  const lines = (cur + "\n" + line).split("\n").slice(-120);
  logEl.textContent = lines.join("\n").trim();
  logEl.scrollTop = logEl.scrollHeight;
}

async function fetchDaemonStatus(): Promise<DaemonStatus | null> {
  try {
    const r = await fetch(`${DAEMON_BASE}/status`);
    if (!r.ok) return null;
    return await r.json();
  } catch {
    return null;
  }
}

async function refreshAll() {
  const env = await invoke<EnvStatus>("studio_environment_status");
  const daemon = env.daemon_running ? await fetchDaemonStatus() : null;

  daemonInd.classList.toggle("ok", Boolean(env.daemon_running));
  daemonLabel.textContent = env.daemon_running
    ? `Daemon online (${daemon?.state ?? "ready"})`
    : "Daemon offline";

  const meta = document.getElementById("device-meta");
  if (meta) meta.textContent = `Device: ${env.os} (${env.arch}) • Workspace: ${env.repo_root}`;

  const envCards = document.getElementById("env-cards");
  if (envCards) {
    const anyKey = env.keys.some((k) => k.configured);
    envCards.innerHTML = [
      ["uv Toolchain", env.uv_installed ? "Installed ✓" : "Missing", env.uv_installed],
      ["Python .venv", env.venv_ready ? "Synced ✓" : "Not synced", env.venv_ready],
      [".env AI Keys", anyKey ? "Configured ✓" : "Needs 1+ key", anyKey],
      ["Local Daemon", env.daemon_running ? "Running ✓" : "Stopped", env.daemon_running],
    ]
      .map(
        ([label, val, ok]) =>
          `<div class="stat-card"><div class="stat-label">${label}</div><div class="stat-val ${ok ? "ok" : "warn"}">${val}</div></div>`
      )
      .join("");
  }

  // Update masked key indicators
  for (const k of env.keys) {
    const badge = document.getElementById(`status-${k.name}`);
    if (badge) badge.textContent = k.configured ? `Saved (${k.preview})` : "";
  }

  // Update permissions panel
  const permList = document.getElementById("perm-list");
  if (permList) {
    const perms = daemon?.permissions ?? {};
    const items = [
      {
        pane: "accessibility",
        title: "Accessibility (UI Tree, Clicks & Typing)",
        ok: perms.accessibility === true,
        desc: "Required for reading app UI elements and executing mouse/keyboard actions.",
      },
      {
        pane: "screen_recording",
        title: "Screen Recording (Visual Grounding)",
        ok: perms.screen_recording === true,
        desc: "Required for visual screenshot grounding on browsers, videos, and iPhone Mirroring.",
      },
      {
        pane: "microphone",
        title: "Microphone (Local On-Device Voice STT)",
        ok: Boolean(env.daemon_running),
        desc: "Audio stays 100% local on device via mlx-whisper / faster-whisper.",
      },
    ];
    permList.innerHTML = items
      .map(
        (it) => `
        <div class="perm-item">
          <div>
            <div class="perm-title">${it.title} — <span class="stat-val ${it.ok ? "ok" : "warn"}">${it.ok ? "Granted ✓" : "Check / Grant"}</span></div>
            <div class="perm-sub">${it.desc}</div>
          </div>
          <button class="btn btn-ghost" data-perm="${it.pane}">Grant Access →</button>
        </div>`
      )
      .join("");
  }

  // Update live activity panel
  const rtCards = document.getElementById("runtime-cards");
  if (rtCards) {
    rtCards.innerHTML = [
      ["HUD State", daemon?.state ?? "OFFLINE", Boolean(daemon)],
      ["OS Adapter", daemon?.adapter ?? env.os, Boolean(daemon)],
      ["Admin Voice Lock", daemon?.voice_enrolled ? "Enrolled ✓" : "Unenrolled", Boolean(daemon?.voice_enrolled)],
      ["Connected HUDs", String(daemon?.clients ?? 0), (daemon?.clients ?? 0) > 0],
    ]
      .map(
        ([label, val, ok]) =>
          `<div class="stat-card"><div class="stat-label">${label}</div><div class="stat-val ${ok ? "ok" : "warn"}">${val}</div></div>`
      )
      .join("");
  }

  const traceList = document.getElementById("trace-list");
  if (traceList) {
    const evs = daemon?.recent_events ?? [];
    traceList.innerHTML = evs.length
      ? evs
          .map((e) => {
            const kind = String(e.event ?? "event");
            const detail = String(e.raw ?? e.verb ?? e.kind ?? e.model ?? "");
            const lat = e.latency_ms ? ` (${e.latency_ms}ms)` : "";
            return `<div class="trace-item">[${kind}] ${detail}${lat}</div>`;
          })
          .join("")
      : `<div class="trace-item">No recent events yet. Start the daemon and say "Hey Dot".</div>`;
  }
}

// Tab switching
document.querySelectorAll<HTMLButtonElement>(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    void refreshAll();
  });
});

// Permission pane buttons (delegated)
document.getElementById("perm-list")?.addEventListener("click", (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-perm]");
  if (btn?.dataset.perm) {
    invoke("studio_open_permission", { pane: btn.dataset.perm }).catch((err) => appendLog(`Error: ${err}`));
  }
});

// Setup & daemon controls
document.getElementById("btn-install-pkgs")?.addEventListener("click", () => {
  appendLog("Running package sync...");
  invoke("studio_install_packages").catch((err) => appendLog(`Install error: ${err}`));
});

document.getElementById("btn-refresh")?.addEventListener("click", () => void refreshAll());

for (const [id, action] of [
  ["btn-start", "start"],
  ["btn-restart", "restart"],
  ["btn-stop", "stop"],
  ["btn-perm-restart", "restart"],
] as const) {
  document.getElementById(id)?.addEventListener("click", async () => {
    try {
      await invoke("studio_daemon_action", { action });
      setTimeout(() => void refreshAll(), 900);
    } catch (err) {
      appendLog(`Daemon ${action} error: ${err}`);
    }
  });
}

// Save AI Keys form
document.getElementById("key-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target as HTMLFormElement;
  const fd = new FormData(form);
  const updates: Record<string, string> = {};
  for (const [k, v] of fd.entries()) {
    const s = String(v).trim();
    if (s) updates[k] = s;
  }
  if (Object.keys(updates).length === 0) {
    appendLog("Enter at least one API key before saving.");
    return;
  }
  try {
    await invoke("studio_save_keys", { updates });
    form.reset();
    appendLog(`Saved ${Object.keys(updates).length} key(s) to .env.`);
    await invoke("studio_daemon_action", { action: "restart" });
    setTimeout(() => void refreshAll(), 1200);
  } catch (err) {
    appendLog(`Save failed: ${err}`);
  }
});

// Check active providers
document.getElementById("btn-check-providers")?.addEventListener("click", async () => {
  const out = document.getElementById("provider-out")!;
  try {
    const r = await fetch(`${DAEMON_BASE}/providers`);
    const data = await r.json();
    out.textContent = JSON.stringify(data, null, 2);
  } catch {
    out.textContent = "Daemon is offline. Click Start in the bottom-left sidebar first.";
  }
});

// Live Rust log streaming
void listen<string>("studio://log", (ev) => appendLog(ev.payload));
void listen<boolean>("studio://install-done", () => void refreshAll());

void refreshAll();
setInterval(() => void refreshAll(), 5000);
