/**
 * Pure HUD view-model + DOM renderer. No Tauri imports here so it is unit-testable;
 * main.ts injects the native window bridge.
 */
import {
  confirmResponse,
  interrupt,
  userInput,
  type HudState,
  type DotMessage,
} from "@dot/protocol";

export const SIZES: Record<HudState, readonly [number, number]> = {
  DORMANT: [48, 48],
  LISTENING: [64, 64],
  ACTING: [200, 48],
  CONFIRM: [260, 96],
  INTERACT: [320, 190],
};

export interface HudView {
  state: HudState;
  label?: string;
  summary?: string;
  requestId?: string;
  message?: string;
  choices?: string[];
  attention?: boolean;
  locked?: boolean;
  connected: boolean;
}

export interface HudDeps {
  send: (msg: DotMessage) => void;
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
  apply(msg: DotMessage): boolean {
    if (msg.method !== "hud.set_state") return false;
    const p = msg.params;
    this.setView({
      state: p.state,
      label: p.label,
      summary: p.tier2_action_summary,
      requestId: p.request_id,
      message: p.message,
      choices: p.choices,
      attention: p.attention,
      locked: p.locked,
    });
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

  /** Toggle the compact INTERACT text/command card (`Cmd+Shift+Space` or expand button). */
  toggleInteract() {
    if (this.view.state === "INTERACT") {
      this.deps.send({ jsonrpc: "2.0", method: "hud.set_state", params: { state: "DORMANT" } });
      this.setView({ state: "DORMANT" });
    } else if (this.view.state !== "CONFIRM") {
      this.deps.send({ jsonrpc: "2.0", method: "hud.set_state", params: { state: "INTERACT" } });
      this.setView({ state: "INTERACT", message: this.view.message, label: this.view.label });
    }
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

  submitInput(text: string, source: "typed" | "chip" = "typed") {
    const trimmed = text.trim();
    if (!trimmed) return;
    this.deps.send(userInput(trimmed, source));
  }

  private setView(next: Omit<HudView, "connected">) {
    const prev = this.view;
    this.view = { ...next, connected: this.view.connected };
    if (next.state !== prev.state) {
      this.deps.resize(next.state);
      this.render();
      return;
    }
    // Flicker-free in-place update while ACTING so the CSS waveform never resets
    if (next.state === "ACTING") {
      this.syncRootMeta();
      const verb = this.root.querySelector<HTMLElement>(".verb");
      if (verb) {
        verb.textContent = next.label ?? "Working";
        return;
      }
    }
    // Preserve active typed input in INTERACT when label/message/choices are unchanged
    if (
      next.state === "INTERACT" &&
      next.label === prev.label &&
      next.message === prev.message &&
      JSON.stringify(next.choices ?? []) === JSON.stringify(prev.choices ?? [])
    ) {
      this.syncRootMeta();
      return;
    }
    this.render();
  }

  private syncRootMeta(): string {
    const { state, label, attention, locked, connected } = this.view;
    this.root.dataset.state = state;
    this.root.dataset.connected = String(connected);
    this.root.dataset.locked = String(Boolean(locked));
    this.root.dataset.attention = String(Boolean(attention));
    const title = connected ? `Dot — ${state.toLowerCase()}` : "Dot — daemon offline";
    this.root.title = label ? `${title}: ${label}` : title;
    return title;
  }

  render() {
    const { state, label, summary, message, choices } = this.view;
    const title = this.syncRootMeta();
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
          <button class="chat-btn" data-action="interact" aria-label="Open text card" title="Open text card">⌨</button>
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
      case "INTERACT": {
        const chipsHtml = (choices ?? [])
          .map((c) => `<button class="chip" data-action="chip" data-chip="${esc(c)}">${esc(c)}</button>`)
          .join("");
        this.root.innerHTML = `<div class="interact" role="dialog" aria-label="Dot Console">
          <div class="i-head" data-hit>
            <span class="i-title">${esc(label ?? "Dot")}</span>
            <button class="i-close" data-action="studio" aria-label="Open Dot Studio" title="Open Dot Studio">⚙</button>
            <button class="i-close" data-action="close-interact" aria-label="Close">×</button>
          </div>
          <div class="i-body">${esc(message ?? "Command Dot in English, हिंदी, or Hinglish…")}</div>
          ${chipsHtml ? `<div class="i-chips">${chipsHtml}</div>` : ""}
          <form class="i-form" data-action="form">
            <input class="i-input" type="text" maxlength="500" placeholder="Type command or PIN…" autocomplete="off" />
            <button class="i-send" type="submit" aria-label="Send">↵</button>
          </form>
        </div>`;
        const inp = this.root.querySelector<HTMLInputElement>(".i-input");
        inp?.focus();
        break;
      }
    }
  }
}
