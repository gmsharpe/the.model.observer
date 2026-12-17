import { coerceField } from "./coercer.ts";
import { cloneSafeParams } from "./sanitize.ts";
import type { JsonRpcRequest, SchemaShape, ValidationOutcome } from "./types.ts";

export function validateJsonRpcCall(
  payload: unknown,
  methodSchemas: Record<string, SchemaShape>,
): ValidationOutcome {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    return { ok: false, errorCode: -32600, errorMessage: "Invalid Request" };
  }
  const req = payload as Partial<JsonRpcRequest>;
  if (req.jsonrpc !== "2.0" || typeof req.method !== "string") {
    return { ok: false, errorCode: -32600, errorMessage: "Invalid JSON-RPC 2.0 envelope" };
  }
  const schema = methodSchemas[req.method];
  if (!schema) {
    return { ok: false, errorCode: -32601, errorMessage: `Method not found: ${req.method}` };
  }

  let rawParams: Record<string, unknown>;
  try {
    rawParams = cloneSafeParams(req.params ?? {});
  } catch (err) {
    return { ok: false, errorCode: -32602, errorMessage: (err as Error).message };
  }

  const out: Record<string, unknown> = Object.create(null);
  for (const [field, spec] of Object.entries(schema)) {
    const val = rawParams[field];
    if (val === undefined || val === null) {
      if (spec.required) {
        return { ok: false, errorCode: -32602, errorMessage: `Missing required field '${field}'` };
      }
      continue;
    }
    try {
      out[field] = coerceField(field, val, spec);
    } catch (err) {
      return { ok: false, errorCode: -32602, errorMessage: (err as Error).message };
    }
  }

  return { ok: true, sanitizedParams: out };
}
