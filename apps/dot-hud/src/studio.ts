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
  autostart_enabled?: boolean;
  keys: KeyStatus[];
}

interface PlaybookSummary {
  id: string;
  goal: string;
  step_count: number;
  steps_summary: string[];
  runs: number;
  updated_at?: string | null;
}

interface AdminSummary {
  id: string;
  name: string;
  phrases: number;
  enrolled_at?: string | null;
}

interface DaemonStatus {
  ok: boolean;
  version: string;
  state: string;
  adapter: string;
  permissions: Record<string, boolean | string>;
  clients: number;
  voice_enrolled: boolean;
  admin_count?: number;
  admins?: AdminSummary[];
  earcons_enabled?: boolean;
  voice_persona?: string;
  playbook_count?: number;
  personal_fact_count?: number;
  active_tasks?: number;
  blackboard_count?: number;
  browser_ext_connected?: boolean;
  stt_model: string;
  recent_events: Array<Record<string, unknown>>;
}

interface TaskSummary {
  id: string;
  goal: string;
  mode: "headless" | "gui";
  status: string;
  outcome?: string | null;
  detail?: string | null;
}

interface BlackboardItem {
  key: string;
  kind: string;
  title: string;
  preview: string;
  metadata?: Record<string, unknown>;
}

interface BrainLessonItem {
  id: number;
  scope_type: string;
  scope_key: string;
  polarity: "do" | "avoid";
  action_kind: string;
  rule: string;
  confidence: number;
  evidence_count: number;
}

interface BrainSynapseItem {
  provider: string;
  model: string;
  ewma_success: number;
  ewma_latency_ms: number;
  total_calls: number;
  score: number;
}

interface BrainCritiqueItem {
  id: number;
  goal: string;
  app_or_domain: string;
  outcome: string;
  root_cause: string;
  optimal_shortcut: string;
}

interface WatchdogItem {
  id: string;
  label: string;
  goal: string;
  kind: string;
  interval_seconds: number;
  last_result?: string;
  run_count?: number;
  triggered_count?: number;
  was_triggered?: boolean;
}

function escHtml(s: string): string {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

const DEFAULT_PROMPTS = [
  "My voice unlocks this device for secure hands-free work.",
  "Mera device sirf meri aawaz se chalna chahiye.",
  "Confirm my identity so background videos are always ignored.",
];
let enrollStep = 0;
let currentEarconsEnabled = true;
let currentAutostartEnabled = false;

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
        okLabel: "Active (Daemon Running) ✓",
        desc: "Audio stays 100% local on device via mlx-whisper / faster-whisper.",
      },
    ];
    permList.innerHTML = items
      .map(
        (it) => `
        <div class="perm-item">
          <div>
            <div class="perm-title">${it.title} — <span class="stat-val ${it.ok ? "ok" : "warn"}">${it.ok ? (it.okLabel ?? "Granted ✓") : "Check / Grant"}</span></div>
            <div class="perm-sub">${it.desc}</div>
          </div>
          <button class="btn btn-ghost" data-perm="${it.pane}">Grant Access →</button>
        </div>`
      )
      .join("");
  }

  // Update Voice Lock & Multi-Admin tab
  const voiceBanner = document.getElementById("voice-lock-banner");
  if (voiceBanner) {
    const count = daemon?.admin_count ?? (daemon?.voice_enrolled ? 1 : 0);
    voiceBanner.className = `stat-val ${count > 0 ? "ok" : "warn"}`;
    voiceBanner.textContent =
      count > 0
        ? `ACTIVE — Listening strictly to ${count} enrolled Admin${count > 1 ? "s" : ""} (pre-STT Silent Shield ON)`
        : "UNENROLLED — Dot currently transcribes surrounding audio. Enroll below to lock to your voice.";
  }

  const adminsList = document.getElementById("admins-list");
  if (adminsList) {
    const admins = daemon?.admins ?? [];
    adminsList.innerHTML = admins.length
      ? admins
          .map(
            (a) => `
          <div class="perm-item">
            <div>
              <div class="perm-title">${a.name} <span class="stat-val ok">(${a.phrases} phrases ✓)</span></div>
              <div class="perm-sub">ID: ${a.id}${a.enrolled_at ? ` • Enrolled ${a.enrolled_at.slice(0, 10)}` : ""}</div>
            </div>
            <button class="btn btn-ghost" data-remove-admin="${a.id}">Remove</button>
          </div>`
          )
          .join("")
      : `<div class="trace-item">No Admins enrolled yet. Enter a name above and record 3 short phrases to activate Admin-Only Voice Lock.</div>`;
  }

  // Update Playbooks & Preferences tab
  currentEarconsEnabled = daemon?.earcons_enabled ?? true;
  currentAutostartEnabled = Boolean(env.autostart_enabled);

  const voiceSel = document.getElementById("voice-persona-select") as HTMLSelectElement | null;
  const voiceStatus = document.getElementById("voice-persona-status");
  if (voiceSel && daemon?.voice_persona) {
    const aliasMap: Record<string, string> = {
      in: "gemini_kore",
      us: "gemini_aoede",
      prabhat_in: "gemini_puck",
      andrew_multi: "gemini_puck",
      kokoro: "kokoro_local",
      macos: "macos_classic",
    };
    const norm = aliasMap[daemon.voice_persona] ?? daemon.voice_persona;
    if (document.activeElement !== voiceSel) voiceSel.value = norm;
    const opt = voiceSel.options[voiceSel.selectedIndex];
    if (voiceStatus && opt) voiceStatus.textContent = opt.text;
  }

  const earconsStatus = document.getElementById("earcons-status");
  if (earconsStatus) {
    earconsStatus.className = `stat-val ${currentEarconsEnabled ? "ok" : "warn"}`;
    earconsStatus.textContent = currentEarconsEnabled ? "Enabled ✓" : "Muted";
  }

  const autostartStatus = document.getElementById("autostart-status");
  if (autostartStatus) {
    autostartStatus.className = `stat-val ${currentAutostartEnabled ? "ok" : "warn"}`;
    autostartStatus.textContent = currentAutostartEnabled ? "Enabled ✓" : "Off";
  }

  const bridgeStatus = document.getElementById("browser-bridge-status");
  if (bridgeStatus) {
    bridgeStatus.textContent = daemon?.browser_ext_connected
      ? "MV3 Extension Connected ✓"
      : env.os === "macos"
        ? "macOS Zero-Install JS Bridge Active ✓"
        : "Load apps/dot-browser-ext in Chrome/Edge";
  }
  const extHint = document.getElementById("browser-ext-hint");
  if (extHint) {
    extHint.textContent = `Extension folder: ${env.repo_root}/apps/dot-browser-ext (ws://127.0.0.1:8765/ws/browser)`;
  }

  const playbooksList = document.getElementById("playbooks-list");
  if (playbooksList) {
    let playbooks: PlaybookSummary[] = [];
    if (env.daemon_running) {
      try {
        const pr = await fetch(`${DAEMON_BASE}/playbooks`);
        if (pr.ok) {
          const pd = await pr.json();
          playbooks = pd.playbooks ?? [];
        }
      } catch {
        // ignore transient offline
      }
    }
    playbooksList.innerHTML = playbooks.length
      ? playbooks
          .map(
            (pb) => `
          <div class="perm-item">
            <div>
              <div class="perm-title">${pb.goal} <span class="stat-val ok">(${pb.step_count} steps • ${pb.runs}× run)</span></div>
              <div class="perm-sub">${pb.steps_summary.join(" → ")}</div>
            </div>
            <button class="btn btn-ghost" data-remove-playbook="${pb.id}">Delete</button>
          </div>`
          )
          .join("")
      : `<div class="trace-item">No learned playbooks yet. Complete any clean 2+ step workflow and Dot will encrypt &amp; cache it automatically.</div>`;
  }

  // Update Brain, Tasks, Blackboard & Personal Profile tab
  const brainCards = document.getElementById("brain-stats-cards");
  const brainList = document.getElementById("brain-lessons-list");
  const critiqueList = document.getElementById("brain-critiques-list");
  if ((brainCards || brainList || critiqueList) && env.daemon_running) {
    try {
      const brResp = await fetch(`${DAEMON_BASE}/brain/summary`);
      if (brResp.ok) {
        const bData = await brResp.json();
        const lessons: BrainLessonItem[] = bData.lessons ?? [];
        const synapses: BrainSynapseItem[] = bData.synapses ?? [];
        const critiques: BrainCritiqueItem[] = bData.critiques ?? [];
        const topSyn = synapses[0]
          ? `${synapses[0].provider} (${Math.round(synapses[0].ewma_latency_ms)}ms)`
          : "Warming up…";
        if (brainCards) {
          brainCards.innerHTML = [
            ["Tasks Experienced", `${bData.episode_count ?? 0} runs`, (bData.episode_count ?? 0) > 0],
            ["Learned App/Site Rules", `${bData.lesson_count ?? 0} rules`, (bData.lesson_count ?? 0) > 0],
            ["Proven GUI Strategies", `${bData.strategy_count ?? 0} flows`, (bData.strategy_count ?? 0) > 0],
            ["Fastest AI Synapse", topSyn, Boolean(synapses[0])],
          ]
            .map(
              ([lbl, val, ok]) =>
                `<div class="stat-card"><div class="stat-label">${lbl}</div><div class="stat-val ${ok ? "ok" : ""}">${val}</div></div>`
            )
            .join("");
        }
        if (brainList) {
          brainList.innerHTML = lessons.length
            ? lessons
                .slice(0, 10)
                .map(
                  (l) => `
                <div class="perm-item">
                  <div>
                    <div class="perm-title"><span class="stat-val ${l.polarity === "do" ? "ok" : "warn"}">[${l.polarity.toUpperCase()}]</span> ${l.scope_key} — <small>${Math.round(l.confidence * 100)}% conf • ${l.evidence_count}× verified</small></div>
                    <div class="perm-sub">${l.rule}</div>
                  </div>
                  <button class="btn btn-ghost btn-sm" data-delete-lesson="${l.id}">Forget</button>
                </div>`
                )
                .join("")
            : `<div class="trace-item">Brain ready — complete or retry any task and Dot automatically distills working recoveries, UI traps, and app/website rules here.</div>`;
        }
        if (critiqueList) {
          critiqueList.innerHTML = critiques.length
            ? critiques
                .slice(0, 4)
                .map(
                  (c) => `
                <div class="perm-item">
                  <div>
                    <div class="perm-title"><span class="stat-val warn">[SELF-CRITIQUE]</span> ${c.app_or_domain} (${c.outcome}) — <small>${c.goal.slice(0, 48)}</small></div>
                    <div class="perm-sub"><strong>Why:</strong> ${c.root_cause} • <strong>Faster Shortcut:</strong> ${c.optimal_shortcut}</div>
                  </div>
                </div>`
                )
                .join("")
            : "";
        }
      }
    } catch {
      // ignore transient offline
    }
  }

  const tasksList = document.getElementById("tasks-list");
  if (tasksList && env.daemon_running) {
    try {
      const tr = await fetch(`${DAEMON_BASE}/tasks`);
      if (tr.ok) {
        const td = await tr.json();
        const tasks: TaskSummary[] = td.tasks ?? [];
        tasksList.innerHTML = tasks.length
          ? tasks
              .slice(0, 12)
              .map(
                (t) => `
              <div class="perm-item">
                <div>
                  <div class="perm-title">[${t.mode.toUpperCase()}] ${t.goal} — <span class="stat-val ${t.status === "done" ? "ok" : "warn"}">${t.status}</span></div>
                  <div class="perm-sub">ID: ${t.id}${t.outcome ? ` • Outcome: ${t.outcome}` : ""}</div>
                </div>
                ${t.status === "running" || t.status === "queued" ? `<button class="btn btn-ghost" data-cancel-task="${t.id}">Cancel</button>` : ""}
              </div>`
              )
              .join("")
          : `<div class="trace-item">No tasks submitted yet. Speak multiple commands or dispatch a background job above.</div>`;
      }
    } catch {
      // ignore transient offline
    }
  }

  const bbList = document.getElementById("blackboard-list");
  if (bbList && env.daemon_running) {
    try {
      const br = await fetch(`${DAEMON_BASE}/blackboard`);
      if (br.ok) {
        const bd = await br.json();
        const items: BlackboardItem[] = bd.items ?? [];
        bbList.innerHTML = items.length
          ? items
              .slice(0, 8)
              .map(
                (it) => `
              <div class="perm-item">
                <div>
                  <div class="perm-title">[${it.kind}] ${it.title}</div>
                  <div class="perm-sub">${it.preview.slice(0, 180)}${it.metadata?.path ? ` • ${String(it.metadata.path)}` : ""}</div>
                </div>
              </div>`
              )
              .join("")
          : `<div class="trace-item">Blackboard empty — deep web research, PDF reads, and generated files appear here automatically.</div>`;
      }
    } catch {
      // ignore
    }
  }

  const wdList = document.getElementById("watchdogs-list");
  if (wdList && env.daemon_running) {
    try {
      const wr = await fetch(`${DAEMON_BASE}/watchdogs`);
      if (wr.ok) {
        const wdata = await wr.json();
        const items: WatchdogItem[] = wdata.watchdogs ?? [];
        wdList.innerHTML = items.length
          ? items
              .map((w) => {
                const mins = Math.max(1, Math.round((w.interval_seconds || 900) / 60));
                return `
              <div class="perm-item">
                <div>
                  <div class="perm-title">[${escHtml(w.kind)}] ${escHtml(w.label)} — <span class="stat-val ${w.was_triggered ? "warn" : "ok"}">every ${mins}m</span></div>
                  <div class="perm-sub">ID: ${escHtml(w.id)} • Runs: ${w.run_count ?? 0} • ${escHtml(w.last_result ?? "scheduled")}</div>
                </div>
                <div style="display:flex;gap:6px;">
                  <button class="btn btn-ghost btn-sm" data-run-watchdog="${escHtml(w.id)}">Run Now</button>
                  <button class="btn btn-ghost btn-sm" data-delete-watchdog="${escHtml(w.id)}">Remove</button>
                </div>
              </div>`;
              })
              .join("")
          : `<div class="trace-item">No watchdogs scheduled yet (e.g. "Check ConfirmTkt every 15 minutes for 3A seat availability").</div>`;
      }
    } catch {
      // ignore transient offline
    }
  }

  const factsList = document.getElementById("profile-facts-list");
  if (factsList && env.daemon_running) {
    try {
      const pr = await fetch(`${DAEMON_BASE}/profile`);
      if (pr.ok) {
        const pd = await pr.json();
        const entries = Object.entries((pd.facts ?? {}) as Record<string, string>);
        factsList.innerHTML = entries.length
          ? entries
              .map(
                ([k, v]) => `
              <div class="perm-item">
                <div>
                  <div class="perm-title">${k}</div>
                  <div class="perm-sub">${v}</div>
                </div>
                <button class="btn btn-ghost" data-delete-fact="${k}">Remove</button>
              </div>`
              )
              .join("")
          : `<div class="trace-item">No personal facts saved yet (e.g. home_station = New Delhi - NDLS, home_city = Delhi).</div>`;
      }
    } catch {
      // ignore
    }
  }

  // Update live activity panel
  const rtCards = document.getElementById("runtime-cards");
  if (rtCards) {
    const count = daemon?.admin_count ?? (daemon?.voice_enrolled ? 1 : 0);
    rtCards.innerHTML = [
      ["HUD State", daemon?.state ?? "OFFLINE", Boolean(daemon)],
      ["OS Adapter", daemon?.adapter ?? env.os, Boolean(daemon)],
      ["Admin Voice Lock", count > 0 ? `Locked (${count} Admin${count > 1 ? "s" : ""}) ✓` : "Unenrolled", count > 0],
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

// Visual 3-Phrase Voice Enrollment Wizard & Multi-Admin removal
function syncEnrollUI(feedback?: string) {
  const stepEl = document.getElementById("enroll-step-label");
  const promptEl = document.getElementById("enroll-prompt-text");
  const fbEl = document.getElementById("enroll-feedback");
  if (stepEl) stepEl.textContent = `Phrase ${Math.min(enrollStep + 1, 3)} of 3 — Click Record & speak clearly:`;
  if (promptEl) promptEl.textContent = `“${DEFAULT_PROMPTS[Math.min(enrollStep, 2)]}”`;
  if (fbEl && feedback !== undefined) fbEl.textContent = feedback;
}

document.getElementById("btn-reset-enroll")?.addEventListener("click", () => {
  enrollStep = 0;
  syncEnrollUI("Reset. Ready to record Phrase 1 of 3.");
});

document.getElementById("btn-record-phrase")?.addEventListener("click", async () => {
  const btn = document.getElementById("btn-record-phrase") as HTMLButtonElement;
  const nameInput = document.getElementById("enroll-name") as HTMLInputElement;
  const name = nameInput?.value.trim() || "Primary Admin";
  btn.disabled = true;
  btn.textContent = "🎙 Listening (3s) — Speak now…";
  syncEnrollUI(`Recording Phrase ${enrollStep + 1}/3 for ${name}…`);
  try {
    const r = await fetch(`${DAEMON_BASE}/voice/enroll/capture`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, duration_s: 3.2, reset: enrollStep === 0 }),
    });
    const data = await r.json();
    if (!r.ok) {
      syncEnrollUI(`Try again: ${data.detail ?? "capture failed"}`);
    } else if (data.done) {
      enrollStep = 0;
      syncEnrollUI(`✓ Enrolled "${name}" & encrypted in ~/.dot/vault.enc! Pre-STT Admin-Only Ears is now ACTIVE.`);
      void refreshAll();
    } else {
      enrollStep = data.step;
      syncEnrollUI(`Captured Phrase ${data.step}/3 ✓ (RMS ${data.rms}). Now click Record for Phrase ${data.step + 1}/3.`);
    }
  } catch {
    syncEnrollUI("Daemon is offline — click Start in the bottom-left sidebar first.");
  } finally {
    btn.disabled = false;
    btn.textContent = "🎙 Record Phrase (3s)";
  }
});

document.getElementById("admins-list")?.addEventListener("click", async (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-remove-admin]");
  const adminId = btn?.dataset.removeAdmin;
  if (!adminId) return;
  try {
    await fetch(`${DAEMON_BASE}/voice/admins/${encodeURIComponent(adminId)}`, { method: "DELETE" });
    syncEnrollUI(`Removed Admin profile (${adminId}).`);
    void refreshAll();
  } catch {
    syncEnrollUI("Failed to remove Admin — check daemon connection.");
  }
});

// Playbooks & Preferences controls
document.getElementById("voice-persona-select")?.addEventListener("change", async (e) => {
  const sel = e.target as HTMLSelectElement;
  try {
    const r = await fetch(`${DAEMON_BASE}/settings/voice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_persona: sel.value }),
    });
    if (r.ok) {
      appendLog(`Switched Dot voice to ${sel.options[sel.selectedIndex]?.text ?? sel.value}.`);
      void refreshAll();
    }
  } catch {
    appendLog("Start the daemon first to change Dot's voice.");
  }
});

document.getElementById("btn-test-voice")?.addEventListener("click", async () => {
  const sel = document.getElementById("voice-persona-select") as HTMLSelectElement | null;
  const btn = document.getElementById("btn-test-voice") as HTMLButtonElement | null;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Speaking…";
  }
  try {
    await fetch(`${DAEMON_BASE}/voice/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_persona: sel?.value ?? "gemini_kore" }),
    });
  } catch {
    appendLog("Daemon offline — click Start first to test voice.");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔊 Test";
    }
  }
});

document.getElementById("btn-toggle-earcons")?.addEventListener("click", async () => {
  try {
    const next = !currentEarconsEnabled;
    const r = await fetch(`${DAEMON_BASE}/settings/preferences`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ earcons_enabled: next }),
    });
    if (r.ok) {
      currentEarconsEnabled = next;
      appendLog(`Audio earcons ${next ? "enabled" : "muted"}.`);
      void refreshAll();
    }
  } catch {
    appendLog("Start the daemon first to update earcon settings.");
  }
});

document.getElementById("btn-toggle-autostart")?.addEventListener("click", async () => {
  try {
    const next = !currentAutostartEnabled;
    currentAutostartEnabled = await invoke<boolean>("studio_set_autostart", { enabled: next });
    appendLog(`Launch at Login ${currentAutostartEnabled ? "enabled" : "disabled"}.`);
    void refreshAll();
  } catch (err) {
    appendLog(`Autostart toggle error: ${err}`);
  }
});

document.getElementById("playbooks-list")?.addEventListener("click", async (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-remove-playbook]");
  const pbId = btn?.dataset.removePlaybook;
  if (!pbId) return;
  try {
    await fetch(`${DAEMON_BASE}/playbooks/${encodeURIComponent(pbId)}`, { method: "DELETE" });
    appendLog(`Deleted playbook ${pbId}.`);
    void refreshAll();
  } catch {
    appendLog("Failed to delete playbook — check daemon connection.");
  }
});

// Tasks, Blackboard & Personal Profile handlers
document.getElementById("task-submit-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const inp = document.getElementById("task-goal-input") as HTMLInputElement;
  const goal = inp?.value.trim() ?? "";
  if (!goal) return;
  try {
    const r = await fetch(`${DAEMON_BASE}/tasks/submit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ goal }),
    });
    if (r.ok) {
      inp.value = "";
      appendLog(`Dispatched task: ${goal}`);
      void refreshAll();
    }
  } catch {
    appendLog("Daemon offline — click Start in the sidebar first.");
  }
});

document.getElementById("btn-cancel-all-tasks")?.addEventListener("click", async () => {
  try {
    await fetch(`${DAEMON_BASE}/tasks/all/cancel`, { method: "POST" });
    appendLog("Cancelled all active tasks.");
    void refreshAll();
  } catch {
    appendLog("Failed to cancel tasks.");
  }
});

document.getElementById("tasks-list")?.addEventListener("click", async (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-cancel-task]");
  const taskId = btn?.dataset.cancelTask;
  if (!taskId) return;
  try {
    await fetch(`${DAEMON_BASE}/tasks/${encodeURIComponent(taskId)}/cancel`, { method: "POST" });
    void refreshAll();
  } catch {
    appendLog("Failed to cancel task.");
  }
});

document.getElementById("btn-clear-blackboard")?.addEventListener("click", async () => {
  try {
    await fetch(`${DAEMON_BASE}/blackboard`, { method: "DELETE" });
    void refreshAll();
  } catch {
    appendLog("Failed to clear blackboard.");
  }
});

document.getElementById("btn-reset-brain")?.addEventListener("click", async () => {
  try {
    await fetch(`${DAEMON_BASE}/brain/clear`, { method: "POST" });
    appendLog("Reset learned Brain episodes & lessons.");
    void refreshAll();
  } catch {
    appendLog("Failed to reset Brain.");
  }
});

document.getElementById("brain-lessons-list")?.addEventListener("click", async (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-delete-lesson]");
  const lid = btn?.dataset.deleteLesson;
  if (!lid) return;
  try {
    await fetch(`${DAEMON_BASE}/brain/lessons/${encodeURIComponent(lid)}`, { method: "DELETE" });
    void refreshAll();
  } catch {
    appendLog("Failed to forget lesson.");
  }
});

document.getElementById("watchdog-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const gInp = document.getElementById("watchdog-goal-input") as HTMLInputElement;
  const iInp = document.getElementById("watchdog-interval-input") as HTMLInputElement;
  const goal = gInp?.value.trim() ?? "";
  const interval_minutes = Math.max(1, Math.min(1440, parseInt(iInp?.value || "15", 10) || 15));
  if (!goal) return;
  try {
    const r = await fetch(`${DAEMON_BASE}/watchdogs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ goal, interval_minutes }),
    });
    if (r.ok) {
      gInp.value = "";
      appendLog(`Scheduled watchdog every ${interval_minutes}m: ${goal}`);
      void refreshAll();
    }
  } catch {
    appendLog("Failed to schedule watchdog.");
  }
});

document.getElementById("watchdogs-list")?.addEventListener("click", async (e) => {
  const target = e.target as HTMLElement;
  const runId = target.closest<HTMLButtonElement>("[data-run-watchdog]")?.dataset.runWatchdog;
  if (runId) {
    try {
      await fetch(`${DAEMON_BASE}/watchdogs/${encodeURIComponent(runId)}/run`, { method: "POST" });
      appendLog(`Triggered watchdog check: ${runId}`);
      void refreshAll();
    } catch {
      appendLog("Failed to run watchdog.");
    }
    return;
  }
  const delId = target.closest<HTMLButtonElement>("[data-delete-watchdog]")?.dataset.deleteWatchdog;
  if (delId) {
    try {
      await fetch(`${DAEMON_BASE}/watchdogs/${encodeURIComponent(delId)}`, { method: "DELETE" });
      appendLog(`Removed watchdog: ${delId}`);
      void refreshAll();
    } catch {
      appendLog("Failed to remove watchdog.");
    }
  }
});

document.getElementById("profile-fact-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const kInp = document.getElementById("fact-key-input") as HTMLInputElement;
  const vInp = document.getElementById("fact-val-input") as HTMLInputElement;
  const k = kInp?.value.trim() ?? "";
  const v = vInp?.value.trim() ?? "";
  if (!k || !v) return;
  try {
    const r = await fetch(`${DAEMON_BASE}/profile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ facts: { [k]: v } }),
    });
    if (r.ok) {
      kInp.value = "";
      vInp.value = "";
      appendLog(`Saved encrypted fact: ${k}`);
      void refreshAll();
    }
  } catch {
    appendLog("Failed to save profile fact.");
  }
});

document.getElementById("profile-facts-list")?.addEventListener("click", async (e) => {
  const btn = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-delete-fact]");
  const k = btn?.dataset.deleteFact;
  if (!k) return;
  try {
    await fetch(`${DAEMON_BASE}/profile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ facts: { [k]: "" } }),
    });
    void refreshAll();
  } catch {
    appendLog("Failed to delete profile fact.");
  }
});

// Live Rust log streaming
void listen<string>("studio://log", (ev) => appendLog(ev.payload));
void listen<boolean>("studio://install-done", () => void refreshAll());

void refreshAll();
setInterval(() => void refreshAll(), 5000);
