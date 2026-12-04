/**
 * @puni/protocol — the single shared wire contract between apps/puni-dot and
 * services/puni-daemon (and later apps/puni-android).
 *
 * Every message is a JSON-RPC 2.0 envelope. Notifications omit `id`.
 * The Pydantic mirror lives in ../python/puni_protocol/messages.py and both
 * implementations are validated against the same ../fixtures directory.
 */
import { z } from "zod";

export const PROTOCOL_VERSION = "0.2.0";
export const DEFAULT_HUD_URL = "ws://127.0.0.1:8765/ws/hud";

export const HudState = z.enum(["DORMANT", "LISTENING", "ACTING", "CONFIRM", "INTERACT"]);
export type HudState = z.infer<typeof HudState>;

export const Tier = z.union([z.literal(0), z.literal(1), z.literal(2)]);
export type Tier = z.infer<typeof Tier>;

const RpcId = z.union([z.string(), z.number().int()]);
const Uuid = z.string().uuid();

function rpc<M extends string, P extends z.ZodTypeAny>(method: M, params: P) {
  return z
    .object({
      jsonrpc: z.literal("2.0"),
      method: z.literal(method),
      params,
      id: RpcId.optional(),
    })
    .strict();
}

export const HudSetStateParams = z
  .object({
    state: HudState,
    label: z.string().max(48).optional(),
    tier2_action_summary: z.string().min(1).max(200).optional(),
    request_id: Uuid.optional(),
    message: z.string().max(500).optional(),
    choices: z.array(z.string().min(1).max(48)).max(4).optional(),
    attention: z.boolean().optional(),
    locked: z.boolean().optional(),
  })
  .strict()
  .refine((p) => p.state !== "CONFIRM" || (!!p.tier2_action_summary && !!p.request_id), {
    message: "CONFIRM requires tier2_action_summary and request_id",
  });

export const InterruptReason = z.enum(["hotkey", "click", "voice", "gesture", "system"]);

export const AgentInterruptParams = z.object({ reason: InterruptReason }).strict();

export const AgentConfirmResponseParams = z
  .object({ request_id: Uuid, approved: z.boolean() })
  .strict();

export const InputSource = z.enum(["typed", "chip"]);

export const AgentUserInputParams = z
  .object({
    text: z.string().min(1).max(500),
    source: InputSource,
  })
  .strict();

export const VoiceTranscriptParams = z
  .object({
    text: z.string(),
    is_final: z.boolean(),
    confidence: z.number().min(0).max(1).optional(),
  })
  .strict();

export const ActionStatus = z.enum(["ok", "denied", "error", "aborted"]);

export const OsActionResultParams = z
  .object({
    action_id: z.string().min(1),
    status: ActionStatus,
    tier: Tier,
    detail: z.string().optional(),
  })
  .strict();

export const HudSetState = rpc("hud.set_state", HudSetStateParams);
export const AgentInterrupt = rpc("agent.interrupt", AgentInterruptParams);
export const AgentConfirmResponse = rpc("agent.confirm_response", AgentConfirmResponseParams);
export const AgentUserInput = rpc("agent.user_input", AgentUserInputParams);
export const VoiceTranscript = rpc("voice.transcript", VoiceTranscriptParams);
export const OsActionResult = rpc("os.action_result", OsActionResultParams);

export const PuniMessage = z.discriminatedUnion("method", [
  HudSetState,
  AgentInterrupt,
  AgentConfirmResponse,
  AgentUserInput,
  VoiceTranscript,
  OsActionResult,
]);
export type PuniMessage = z.infer<typeof PuniMessage>;
export type HudSetState = z.infer<typeof HudSetState>;
export type AgentInterrupt = z.infer<typeof AgentInterrupt>;
export type AgentConfirmResponse = z.infer<typeof AgentConfirmResponse>;
export type AgentUserInput = z.infer<typeof AgentUserInput>;

/** JSON-RPC error envelope the daemon returns for malformed input. */
export const RpcError = z.object({
  jsonrpc: z.literal("2.0"),
  id: RpcId.nullable(),
  error: z.object({ code: z.number().int(), message: z.string(), data: z.unknown().optional() }),
});

/** Parse an untrusted inbound frame. Returns null instead of throwing. */
export function parseMessage(raw: unknown): PuniMessage | null {
  let value = raw;
  if (typeof raw === "string") {
    try {
      value = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  const r = PuniMessage.safeParse(value);
  return r.success ? r.data : null;
}

export function interrupt(reason: z.infer<typeof InterruptReason>): AgentInterrupt {
  return { jsonrpc: "2.0", method: "agent.interrupt", params: { reason } };
}

export function confirmResponse(request_id: string, approved: boolean): AgentConfirmResponse {
  return { jsonrpc: "2.0", method: "agent.confirm_response", params: { request_id, approved } };
}

export function userInput(text: string, source: z.infer<typeof InputSource> = "typed"): AgentUserInput {
  return { jsonrpc: "2.0", method: "agent.user_input", params: { text, source } };
}
