/**
 * Cloudflare Edge Sandbox Coordinator (`@cloudflare/sandbox` + Durable Object `ctx.container`)
 *
 * Architectural responsibilities:
 * 1. Verifies timestamped HMAC-SHA256 signatures (`X-Sandbox-Timestamp`, `X-Sandbox-Signature`)
 *    within a strict 60-second replay window before waking any Durable Object or container.
 * 2. Binds an isolated non-root Linux container (`uid=10001`) per debugging session via `ctx.container`.
 * 3. Persists turn counters in embedded Durable Object SQLite so the DO hibernates at $0 between
 *    20-turn LLM reasoning pauses while active container vCPU drops to $0 during I/O wait.
 * 4. Calls `await this.ctx.container.destroy()` immediately upon turn-20 final diff extraction
 *    (or explicit `/destroy`) to eliminate `sleepAfter` idle memory GB-second tail billing.
 */
import { DurableObject } from "cloudflare:workers";

export interface Env {
  SANDBOX_COORDINATOR: DurableObjectNamespace<SandboxCoordinatorDO>;
  SNAPSHOT_BUCKET: R2Bucket;
  SANDBOX_BRIDGE_HMAC_SECRET: string;
  MAX_TURNS_PER_SESSION?: string;
}

const REPLAY_WINDOW_SECONDS = 60;
const SANDBOX_INTERNAL_PORT = 8080;

async function sha256Hex(payload: ArrayBuffer | Uint8Array | string): Promise<string> {
  const bytes =
    typeof payload === "string"
      ? new TextEncoder().encode(payload)
      : payload instanceof Uint8Array
        ? payload
        : new Uint8Array(payload);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function computeHmacHex(secret: string, canonical: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(canonical));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function timingSafeEqualHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export async function verifyHmacRequest(
  request: Request,
  bodyBytes: ArrayBuffer,
  secret: string,
): Promise<{ ok: boolean; reason?: string }> {
  if (!secret) {
    return { ok: false, reason: "SANDBOX_BRIDGE_HMAC_SECRET not configured" };
  }
  const tsHeader = request.headers.get("X-Sandbox-Timestamp");
  const sigHeader = request.headers.get("X-Sandbox-Signature");
  if (!tsHeader || !sigHeader) {
    return { ok: false, reason: "Missing X-Sandbox-Timestamp or X-Sandbox-Signature" };
  }
  const tsSeconds = Number.parseInt(tsHeader, 10);
  if (!Number.isFinite(tsSeconds)) {
    return { ok: false, reason: "Invalid timestamp format" };
  }
  const nowSeconds = Math.floor(Date.now() / 1000);
  if (Math.abs(nowSeconds - tsSeconds) > REPLAY_WINDOW_SECONDS) {
    return { ok: false, reason: "Timestamp outside 60s replay protection window" };
  }

  const url = new URL(request.url);
  const bodyHash = await sha256Hex(bodyBytes);
  const canonical = `${tsSeconds}.${request.method.toUpperCase()}.${url.pathname}.${bodyHash}`;
  const expectedSig = await computeHmacHex(secret, canonical);
  if (!timingSafeEqualHex(expectedSig, sigHeader.toLowerCase())) {
    return { ok: false, reason: "HMAC-SHA256 signature mismatch" };
  }
  return { ok: true };
}

export class SandboxCoordinatorDO extends DurableObject<Env> {
  private readonly maxTurns: number;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    this.maxTurns = Number.parseInt(env.MAX_TURNS_PER_SESSION ?? "20", 10);
    this.ctx.storage.sql.exec(`
      CREATE TABLE IF NOT EXISTS session_meta (
        session_id TEXT PRIMARY KEY,
        turns_executed INTEGER NOT NULL DEFAULT 0,
        created_at_ms INTEGER NOT NULL,
        destroyed_at_ms INTEGER
      );
    `);
  }

  private ensureContainerRunning(): void {
    const container = (this.ctx as unknown as { container?: { running: boolean; start: (opts?: unknown) => void } })
      .container;
    if (container && !container.running) {
      container.start({
        enableInternet: false,
        env: {
          SANDBOX_BRIDGE_HMAC_SECRET: this.env.SANDBOX_BRIDGE_HMAC_SECRET,
          SANDBOX_NON_ROOT_UID: "10001",
        },
      });
    }
  }

  private async destroyContainerNow(sessionId: string): Promise<boolean> {
    const container = (
      this.ctx as unknown as { container?: { running: boolean; destroy: () => Promise<void> } }
    ).container;
    let destroyed = false;
    if (container && container.running) {
      await container.destroy();
      destroyed = true;
    }
    this.ctx.storage.sql.exec(
      `UPDATE session_meta SET destroyed_at_ms = ? WHERE session_id = ?`,
      Date.now(),
      sessionId,
    );
    return destroyed;
  }

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const match = url.pathname.match(/^\/v1\/sandbox\/([a-zA-Z0-9_-]+)\/(init|exec|diff|destroy)$/);
    if (!match) {
      return Response.json({ error: "Not found" }, { status: 404 });
    }
    const [, sessionId, action] = match;

    if (action === "destroy") {
      const destroyed = await this.destroyContainerNow(sessionId);
      await this.ctx.storage.deleteAll();
      return Response.json({
        session_id: sessionId,
        status: "destroyed",
        container_terminated: destroyed,
        sleep_after_tail_seconds: 0,
      });
    }

    this.ensureContainerRunning();
    this.ctx.storage.sql.exec(
      `INSERT INTO session_meta (session_id, turns_executed, created_at_ms)
       VALUES (?, 0, ?)
       ON CONFLICT(session_id) DO NOTHING`,
      sessionId,
      Date.now(),
    );

    if (action === "exec") {
      this.ctx.storage.sql.exec(
        `UPDATE session_meta SET turns_executed = turns_executed + 1 WHERE session_id = ?`,
        sessionId,
      );
    }

    const container = (
      this.ctx as unknown as {
        container?: { getTcpPort: (port: number) => { fetch: (req: Request) => Promise<Response> } };
      }
    ).container;

    if (!container) {
      return Response.json({ error: "Container binding unavailable in local preview" }, { status: 503 });
    }

    const upstreamReq = new Request(`http://container${url.pathname}${url.search}`, {
      method: request.method,
      headers: request.headers,
      body: request.body,
    });
    const upstreamResp = await container.getTcpPort(SANDBOX_INTERNAL_PORT).fetch(upstreamReq);

    // Turn-20 explicit destroy guardrail: extract diff, snapshot to ephemeral R2 if requested, then kill container immediately
    const row = this.ctx.storage.sql
      .exec<{ turns_executed: number }>(
        `SELECT turns_executed FROM session_meta WHERE session_id = ?`,
        sessionId,
      )
      .toArray()[0];

    const autoDestroyHeader = request.headers.get("X-Sandbox-Destroy-After-Diff") === "true";
    if (action === "diff" && (autoDestroyHeader || (row && row.turns_executed >= this.maxTurns))) {
      const payloadText = await upstreamResp.text();
      await this.env.SNAPSHOT_BUCKET.put(`diffs/${sessionId}.json`, payloadText);
      await this.destroyContainerNow(sessionId);
      return new Response(payloadText, {
        status: upstreamResp.status,
        headers: {
          "Content-Type": "application/json",
          "X-Sandbox-Container-Destroyed": "true",
        },
      });
    }

    return upstreamResp;
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/healthz") {
      return Response.json({ ok: true, service: "cloudflare-sandbox-coordinator" });
    }

    const bodyBytes = await request.arrayBuffer();
    const verification = await verifyHmacRequest(request, bodyBytes, env.SANDBOX_BRIDGE_HMAC_SECRET);
    if (!verification.ok) {
      return Response.json({ error: "Unauthorized", detail: verification.reason }, { status: 401 });
    }

    const match = url.pathname.match(/^\/v1\/sandbox\/([a-zA-Z0-9_-]+)\//);
    if (!match) {
      return Response.json({ error: "Invalid sandbox route" }, { status: 404 });
    }
    const sessionId = match[1];
    const id = env.SANDBOX_COORDINATOR.idFromName(sessionId);
    const stub = env.SANDBOX_COORDINATOR.get(id);

    const forwarded = new Request(request.url, {
      method: request.method,
      headers: request.headers,
      body: bodyBytes.byteLength > 0 ? bodyBytes : undefined,
    });
    return stub.fetch(forwarded);
  },
};
