import assert from "node:assert/strict";
import test from "node:test";
import { validateJsonRpcCall } from "../src/index.ts";
import type { SchemaShape } from "../src/index.ts";

const SCHEMAS: Record<string, SchemaShape> = {
  "sandbox.exec": {
    timeoutSec: { type: "integer", required: true, min: 1, max: 300 },
    dryRun: { type: "boolean", required: true },
    command: { type: "string", required: true },
  },
};

test("security: rejects __proto__ and constructor prototype-pollution payloads", () => {
  const rawPayload = JSON.parse(
    '{"jsonrpc":"2.0","id":9,"method":"sandbox.exec","params":{"timeoutSec":10,"dryRun":false,"command":"echo ok","__proto__":{"polluted":true}}}',
  );
  const res = validateJsonRpcCall(rawPayload, SCHEMAS);
  assert.equal(res.ok, false);
  assert.equal(res.errorCode, -32602);
  assert.equal(({} as Record<string, unknown>).polluted, undefined);
});

test("rejects empty string and boolean masquerading as integer", () => {
  const emptyInt = validateJsonRpcCall(
    {
      jsonrpc: "2.0",
      id: 10,
      method: "sandbox.exec",
      params: { timeoutSec: "   ", dryRun: true, command: "pwd" },
    },
    SCHEMAS,
  );
  assert.equal(emptyInt.ok, false);

  const boolAsInt = validateJsonRpcCall(
    {
      jsonrpc: "2.0",
      id: 11,
      method: "sandbox.exec",
      params: { timeoutSec: true, dryRun: true, command: "pwd" },
    },
    SCHEMAS,
  );
  assert.equal(boolAsInt.ok, false);
});
