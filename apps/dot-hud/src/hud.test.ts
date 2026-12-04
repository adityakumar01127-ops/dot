import { describe, expect, it, vi, beforeEach } from "vitest";
import { DotMessage } from "@dot/protocol";
import { Hud, SIZES } from "./hud";
import { backoffDelay, HudSocket } from "./ws";

const RID = "3f0e9a52-7c1b-4f7e-9d6a-2b8f1c4e5a10";
const set = (params: Record<string, unknown>) =>
  DotMessage.parse({ jsonrpc: "2.0", method: "hud.set_state", params });

describe("Hud", () => {
  let root: HTMLElement;
  let send: ReturnType<typeof vi.fn>;
  let resize: ReturnType<typeof vi.fn>;
  let hud: Hud;

  beforeEach(() => {
    root = document.createElement("div");
    send = vi.fn();
    resize = vi.fn();
    hud = new Hud(root, { send, resize });
  });

  it("starts DORMANT with a dot", () => {
    expect(root.dataset.state).toBe("DORMANT");
    expect(root.querySelector(".dot")).not.toBeNull();
  });

  it("resizes the native window only when the state changes", () => {
    hud.apply(set({ state: "LISTENING" }));
    hud.apply(set({ state: "LISTENING" }));
    hud.apply(set({ state: "ACTING", label: "Opening Safari" }));
    hud.apply(set({ state: "ACTING", label: "Typing" }));
    expect(resize.mock.calls.map((c) => c[0])).toEqual(["LISTENING", "ACTING"]);
    expect(root.querySelector(".verb")!.textContent).toBe("Typing");
  });

  it("maps every state to the specified window size", () => {
    expect(SIZES).toEqual({
      DORMANT: [48, 48],
      LISTENING: [64, 64],
      ACTING: [200, 48],
      CONFIRM: [260, 96],
      INTERACT: [320, 190],
    });
  });

  it("clicking in ACTING aborts via agent.interrupt and goes DORMANT immediately", () => {
    hud.apply(set({ state: "ACTING", label: "x" }));
    hud.click();
    expect(send).toHaveBeenCalledWith({ jsonrpc: "2.0", method: "agent.interrupt", params: { reason: "click" } });
    expect(hud.view.state).toBe("DORMANT");
  });

  it("kill switch works even from CONFIRM", () => {
    hud.apply(set({ state: "CONFIRM", tier2_action_summary: "Delete x", request_id: RID }));
    hud.kill();
    expect(send.mock.calls[0][0].params.reason).toBe("hotkey");
    expect(hud.view.state).toBe("DORMANT");
  });

  it("CONFIRM renders summary safely and approve/cancel send confirm_response", () => {
    hud.apply(set({ state: "CONFIRM", tier2_action_summary: "<img src=x onerror=alert(1)>", request_id: RID }));
    expect(root.querySelector("img")).toBeNull();
    expect(root.querySelector(".summary")!.textContent).toContain("<img");
    hud.respond(true);
    hud.respond(false);
    expect(send.mock.calls.map((c) => c[0].params)).toEqual([
      { request_id: RID, approved: true },
      { request_id: RID, approved: false },
    ]);
  });

  it("INTERACT renders message, escapes chips, and sends agent.user_input", () => {
    hud.apply(
      set({
        state: "INTERACT",
        label: "Choose target",
        message: "Which YouTube app?",
        choices: ["Desktop App", "<b>Safari</b>"],
        attention: true,
      }),
    );
    expect(root.dataset.state).toBe("INTERACT");
    expect(root.dataset.attention).toBe("true");
    expect(root.querySelectorAll(".chip")).toHaveLength(2);
    expect(root.querySelector("b")).toBeNull();

    hud.submitInput("Photos kholo", "typed");
    expect(send).toHaveBeenCalledWith({
      jsonrpc: "2.0",
      method: "agent.user_input",
      params: { text: "Photos kholo", source: "typed" },
    });
  });

  it("reflects Silent Shield locked state", () => {
    hud.apply(set({ state: "DORMANT", locked: true, label: "Admin voice required" }));
    expect(root.dataset.locked).toBe("true");
  });

  it("respond is a no-op outside CONFIRM", () => {
    hud.respond(true);
    expect(send).not.toHaveBeenCalled();
  });

  it("clicking the dormant dot requests LISTENING", () => {
    hud.click();
    expect(send.mock.calls[0][0]).toEqual({ jsonrpc: "2.0", method: "hud.set_state", params: { state: "LISTENING" } });
  });

  it("reflects connection status", () => {
    hud.setConnected(true);
    expect(root.dataset.connected).toBe("true");
    hud.setConnected(false);
    expect(root.title).toContain("offline");
  });

  it("updates ACTING verb in-place without recreating the waveform DOM node", () => {
    hud.apply(set({ state: "ACTING", label: "Watching screen…" }));
    const waveBefore = root.querySelector(".wave");
    hud.apply(set({ state: "ACTING", label: "Opening YouTube" }));
    expect(root.querySelector(".wave")).toBe(waveBefore);
    expect(root.querySelector(".verb")?.textContent).toBe("Opening YouTube");
  });

  it("preserves typed INTERACT input when an identical state update arrives", () => {
    hud.apply(set({ state: "INTERACT", label: "Dot", message: "Ready" }));
    const inp = root.querySelector<HTMLInputElement>(".i-input")!;
    inp.value = "open safari";
    hud.apply(set({ state: "INTERACT", label: "Dot", message: "Ready" }));
    expect(root.querySelector<HTMLInputElement>(".i-input")?.value).toBe("open safari");
  });
});

describe("HudSocket", () => {
  it("backs off exponentially with a cap", () => {
    expect([0, 1, 2, 3, 4, 5, 10].map((a) => backoffDelay(a))).toEqual([250, 500, 1000, 2000, 4000, 5000, 5000]);
  });

  it("reconnects after close and validates inbound frames", () => {
    vi.useFakeTimers();
    const sockets: any[] = [];
    class FakeWS {
      readyState = 0;
      sent: string[] = [];
      onopen?: () => void;
      onmessage?: (e: { data: string }) => void;
      onclose?: () => void;
      onerror?: () => void;
      constructor(public url: string) {
        sockets.push(this);
      }
      send(d: string) {
        this.sent.push(d);
      }
      close() {
        this.readyState = 3;
        this.onclose?.();
      }
    }
    const onMessage = vi.fn();
    const onStatus = vi.fn();
    const s = new HudSocket({ url: "ws://x", onMessage, onStatus, WebSocketImpl: FakeWS as any });
    s.start();
    sockets[0].readyState = 1;
    sockets[0].onopen();
    sockets[0].onmessage({ data: '{"jsonrpc":"2.0","method":"hud.set_state","params":{"state":"ACTING"}}' });
    sockets[0].onmessage({ data: '{"jsonrpc":"2.0","method":"hud.set_state","params":{"state":"BOGUS"}}' });
    expect(onMessage).toHaveBeenCalledTimes(1);
    sockets[0].close();
    expect(onStatus).toHaveBeenLastCalledWith(false);
    expect(s.send({ jsonrpc: "2.0", method: "agent.interrupt", params: { reason: "hotkey" } })).toBe(false);
    vi.advanceTimersByTime(250);
    expect(sockets).toHaveLength(2);
    s.stop();
    vi.useRealTimers();
  });
});
