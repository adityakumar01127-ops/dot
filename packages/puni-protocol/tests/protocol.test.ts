import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { PuniMessage, parseMessage, interrupt, confirmResponse } from "../src/index";

const here = dirname(fileURLToPath(import.meta.url));
type Case = { name: string; message: unknown };
const load = (f: string): Case[] => JSON.parse(readFileSync(join(here, "..", "fixtures", f), "utf8"));

describe("protocol fixtures (shared with Pydantic)", () => {
  for (const c of load("valid.json")) {
    it(`accepts ${c.name}`, () => {
      const r = PuniMessage.safeParse(c.message);
      expect(r.success, JSON.stringify(!r.success && r.error.issues)).toBe(true);
    });
  }
  for (const c of load("invalid.json")) {
    it(`rejects ${c.name}`, () => {
      expect(PuniMessage.safeParse(c.message).success).toBe(false);
    });
  }
});

describe("helpers", () => {
  it("parseMessage handles strings and garbage", () => {
    expect(parseMessage('{"jsonrpc":"2.0","method":"agent.interrupt","params":{"reason":"hotkey"}}')?.method).toBe(
      "agent.interrupt",
    );
    expect(parseMessage("{not json")).toBeNull();
    expect(parseMessage(42)).toBeNull();
  });
  it("builders produce valid messages", () => {
    expect(PuniMessage.safeParse(interrupt("hotkey")).success).toBe(true);
    expect(PuniMessage.safeParse(confirmResponse("3f0e9a52-7c1b-4f7e-9d6a-2b8f1c4e5a10", true)).success).toBe(true);
  });
});
