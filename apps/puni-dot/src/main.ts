import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { DEFAULT_HUD_URL } from "@puni/protocol";
import { Hud } from "./hud";
import { HudSocket } from "./ws";

const root = document.getElementById("hud")!;
const win = getCurrentWindow();

let socket: HudSocket;
const hud = new Hud(root, {
  send: (m) => {
    if (!socket.send(m)) console.warn("puni: daemon offline, not sent", m.method);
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

// Global kill switch is registered natively (Rust) and forwarded here.
listen("puni://kill", () => hud.kill("hotkey"));

invoke<{ active: string | null; error: string | null }>("shortcut_status").then((s) => {
  if (s.error) console.error("puni: kill-switch hotkey problem:", s.error);
  if (s.active) root.dataset.killswitch = s.active;
});

// --- click vs. drag ----------------------------------------------------------
const DRAG_PX = 3;
let down: { x: number; y: number } | null = null;

root.addEventListener("mousedown", (e) => {
  if (e.button !== 0) return;
  const t = e.target as HTMLElement;
  if (t.closest("[data-action]")) return; // buttons handle themselves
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
  if (down && t.closest("[data-hit]")) hud.click();
  down = null;
});

root.addEventListener("click", (e) => {
  const action = (e.target as HTMLElement).closest<HTMLElement>("[data-action]")?.dataset.action;
  if (action === "stop") hud.kill("click");
  else if (action === "approve") hud.respond(true);
  else if (action === "cancel") hud.respond(false);
});

// After a drag ends, snap back to the right edge (Rust skips no-op moves, so no loop).
let snapTimer: ReturnType<typeof setTimeout> | undefined;
win.onMoved(() => {
  clearTimeout(snapTimer);
  snapTimer = setTimeout(() => invoke("snap_to_edge").catch(() => {}), 180);
});
