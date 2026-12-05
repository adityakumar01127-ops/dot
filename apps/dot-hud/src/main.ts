import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { DEFAULT_HUD_URL } from "@dot/protocol";
import { Hud } from "./hud";
import { HudSocket } from "./ws";

const root = document.getElementById("hud")!;
const win = getCurrentWindow();

let socket: HudSocket;
const hud = new Hud(root, {
  send: (m) => {
    if (!socket.send(m)) console.warn("dot: daemon offline, not sent", m.method);
  },
  resize: (state) => {
    invoke("resize_for_state", { state }).catch((e) => console.error("resize failed", e));
  },
});

socket = new HudSocket({
  url: DEFAULT_HUD_URL,
  onMessage: (m) => hud.apply(m),
  onStatus: (c) => hud.setConnected(c),
});
socket.start();

// Global kill switch & quick-interact card shortcuts forwarded from Rust.
listen("dot://kill", () => hud.kill("hotkey"));
listen("dot://interact", () => hud.toggleInteract());
listen("dot://toggle-listen", () => hud.click());

invoke<{ active: string | null; error: string | null }>("shortcut_status").then((s) => {
  if (s.error) console.error("dot: kill-switch hotkey problem:", s.error);
  if (s.active) root.dataset.killswitch = s.active;
});

// Right-clicking the dot/ring opens the compact INTERACT text card.
root.addEventListener("contextmenu", (e) => {
  e.preventDefault();
  hud.toggleInteract();
});

// --- click vs. drag ----------------------------------------------------------
const DRAG_PX = 3;
let down: { x: number; y: number } | null = null;

root.addEventListener("mousedown", (e) => {
  if (e.button !== 0) return;
  const t = e.target as HTMLElement;
  if (t.closest("[data-action], input, form")) return;
  if (!t.closest("[data-hit]")) return;
  down = { x: e.screenX, y: e.screenY };
});

root.addEventListener("mousemove", (e) => {
  if (!down) return;
  if (Math.abs(e.screenX - down.x) + Math.abs(e.screenY - down.y) > DRAG_PX) {
    down = null;
    win.startDragging().catch(() => {});
  }
});

root.addEventListener("mouseup", (e) => {
  const t = e.target as HTMLElement;
  if (down && t.closest("[data-hit]") && hud.view.state !== "INTERACT") hud.click();
  down = null;
});

root.addEventListener("click", (e) => {
  const el = (e.target as HTMLElement).closest<HTMLElement>("[data-action]");
  const action = el?.dataset.action;
  if (action === "stop") hud.kill("click");
  else if (action === "approve") hud.respond(true);
  else if (action === "cancel") hud.respond(false);
  else if (action === "interact" || action === "close-interact") hud.toggleInteract();
  else if (action === "studio") invoke("open_studio").catch((err) => console.error("studio failed", err));
  else if (action === "chip" && el?.dataset.chip) hud.submitInput(el.dataset.chip, "chip");
});

root.addEventListener("submit", (e) => {
  e.preventDefault();
  const inp = root.querySelector<HTMLInputElement>(".i-input");
  if (inp && inp.value.trim()) {
    hud.submitInput(inp.value, "typed");
    inp.value = "";
  }
});

// After a drag ends, snap back to the right edge (Rust skips no-op moves, so no loop).
let snapTimer: ReturnType<typeof setTimeout> | undefined;
win.onMoved(() => {
  clearTimeout(snapTimer);
  snapTimer = setTimeout(() => invoke("snap_to_edge").catch(() => {}), 180);
});
