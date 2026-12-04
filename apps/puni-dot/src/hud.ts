/**
 * Pure HUD view-model + DOM renderer. No Tauri imports here so it is unit-testable;
 * main.ts injects the native window bridge.
 */
import { confirmResponse, interrupt, type HudState, type PuniMessage } from "@puni/protocol";

export const SIZES: Record<HudState, readonly [number, number]> = {
  DORMANT: [48, 48],
  LISTENING: [64, 64],
  ACTING: [200, 48],
  CONFIRM: [260, 96],
};

export interface HudView {
  state: HudState;
  label?: string;
  summary?: string;
  requestId?: string;
  connected: boolean;
}

export interface HudDeps {
  send: (msg: PuniMessage) => void;
  resize: (state: HudState) => void;
}

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export class Hud {
  view: HudView = { state: "DORMANT", connected: false };

  constructor(private root: HTMLElement, private deps: HudDeps) {
    this.render();
  }

  /** Apply an inbound protocol message. Returns true if the HUD changed. */
  apply(msg: PuniMessage): boolean {
    if (msg.method !== "hud.set_state") return false;
    const p = msg.params;
    this.setView({ state: p.state, label: p.label, summary: p.tier2_action_summary, requestId: p.request_id });
    return true;
  }

  setConnected(connected: boolean) {
    if (connected === this.view.connected) return;
    this.view = { ...this.view, connected };
    this.render();
  }

  /** Kill switch: abort locally first so the UI reacts even if the daemon is gone. */
  kill(reason: "hotkey" | "click" = "hotkey") {
    this.deps.send(interrupt(reason));
    this.setView({ state: "DORMANT" });
  }

  /** Primary click on the dot/pill (not a drag). */
  click() {
    const s = this.view.state;
    if (s === "ACTING") this.kill("click");
    else if (s === "DORMANT")
      this.deps.send({ jsonrpc: "2.0", method: "hud.set_state", params: { state: "LISTENING" } });
    else if (s === "LISTENING")
      this.deps.send({ jsonrpc: "2.0", method: "hud.set_state", params: { state: "DORMANT" } });
  }

  respond(approved: boolean) {
    if (this.view.state !== "CONFIRM" || !this.view.requestId) return;
    this.deps.send(confirmResponse(this.view.requestId, approved));
  }

  private setView(next: Omit<HudView, "connected">) {
    const prev = this.view.state;
    this.view = { ...next, connected: this.view.connected };
    if (next.state !== prev) this.deps.resize(next.state);
    this.render();
  }

  render() {
    const { state, label, summary, connected } = this.view;
    this.root.dataset.state = state;
    this.root.dataset.connected = String(connected);
    const title = connected ? `Puni — ${state.toLowerCase()}` : "Puni — daemon offline";
    this.root.title = label ? `${title}: ${label}` : title;
    switch (state) {
      case "DORMANT":
        this.root.innerHTML = `<div class="dot" data-hit aria-label="${esc(title)}"></div>${
          label ? `<span class="sr">${esc(label)}</span>` : ""
        }`;
        break;
      case "LISTENING":
        this.root.innerHTML = `<div class="ring" data-hit aria-label="Listening"><div class="core"></div></div>`;
        break;
      case "ACTING":
        this.root.innerHTML = `<div class="pill" data-hit>
          <span class="wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>
          <span class="verb">${esc(label ?? "Working")}</span>
          <button class="stop" data-action="stop" aria-label="Stop">■</button>
        </div>`;
        break;
      case "CONFIRM":
        this.root.innerHTML = `<div class="confirm" role="alertdialog" aria-label="Confirm action">
          <p class="summary">${esc(summary ?? "Confirm action")}</p>
          <div class="row">
            <button class="cancel" data-action="cancel">Cancel</button>
            <button class="approve" data-action="approve">Approve</button>
          </div>
        </div>`;
        break;
    }
  }
}
