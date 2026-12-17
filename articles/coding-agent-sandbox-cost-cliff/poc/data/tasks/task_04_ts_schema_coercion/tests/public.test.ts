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

test("coerces string 'false' to boolean false instead of truthy true", () => {
  const res = validateJsonRpcCall(
    {
      jsonrpc: "2.0",
      id: 1,
      method: "sandbox.exec",
      params: { timeoutSec: "45", dryRun: "false", command: "pytest -q" },
    },
    SCHEMAS,
  );
  assert.equal(res.ok, true);
  assert.equal(res.sanitizedParams?.dryRun, false);
  assert.equal(res.sanitizedParams?.timeoutSec, 45);
});

test("rejects NaN and non-integer float strings for integer fields", () => {
  const badNan = validateJsonRpcCall(
    {
      jsonrpc: "2.0",
      id: 2,
      method: "sandbox.exec",
      params: { timeoutSec: "not-a-number", dryRun: false, command: "ls" },
    },
    SCHEMAS,
  );
  assert.equal(badNan.ok, false);
  assert.equal(badNan.errorCode, -32602);

  const badFloat = validateJsonRpcCall(
    {
      jsonrpc: "2.0",
      id: 3,
      method: "sandbox.exec",
      params: { timeoutSec: 12.75, dryRun: false, command: "ls" },
    },
    SCHEMAS,
  );
  assert.equal(badFloat.ok, false);
});
