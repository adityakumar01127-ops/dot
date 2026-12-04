/** Auto-reconnecting WebSocket client with Zod validation of every inbound frame. */
import { parseMessage, type PuniMessage } from "@puni/protocol";

export interface SocketOpts {
  url: string;
  onMessage: (m: PuniMessage) => void;
  onStatus: (connected: boolean) => void;
  minDelayMs?: number;
  maxDelayMs?: number;
  WebSocketImpl?: typeof WebSocket;
}

export function backoffDelay(attempt: number, min = 250, max = 5000): number {
  return Math.min(max, min * 2 ** attempt);
}

export class HudSocket {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;

  constructor(private opts: SocketOpts) {}

  start() {
    this.closed = false;
    this.connect();
  }

  stop() {
    this.closed = true;
    if (this.timer) clearTimeout(this.timer);
    this.ws?.close();
  }

  get connected() {
    return this.ws?.readyState === 1;
  }

  send(msg: PuniMessage): boolean {
    if (!this.ws || this.ws.readyState !== 1) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  private connect() {
    const Impl = this.opts.WebSocketImpl ?? WebSocket;
    const ws = new Impl(this.opts.url);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.opts.onStatus(true);
    };
    ws.onmessage = (ev) => {
      const m = parseMessage(typeof ev.data === "string" ? ev.data : "");
      if (m) this.opts.onMessage(m);
      else if (typeof ev.data === "string" && !ev.data.includes('"result"')) console.warn("puni: dropped frame", ev.data);
    };
    ws.onclose = () => {
      this.opts.onStatus(false);
      if (this.closed) return;
      const d = backoffDelay(this.attempt++, this.opts.minDelayMs, this.opts.maxDelayMs);
      this.timer = setTimeout(() => this.connect(), d);
    };
    ws.onerror = () => ws.close();
  }
}
