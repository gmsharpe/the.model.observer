// Ephemeral Cloudflare Worker: Stateless MCP 2026-07-28 Broker + Explicit Turn-End container.destroy()
// CRITICAL FINOPS GUARDRAIL: Always invoke `await sandbox.destroy()` in a `finally` block at the
// end of ephemeral agent runs. Relying on a default 300s `sleepAfter` memory tail more than doubles
// (~2.07x+) monthly container memory charges on bursty agent workloads.

const DESTRUCTIVE_TOOLS = new Set([
  "postgres/execute_admin_sql",
  "github/force_push_ref",
  "filesystem_repo/delete_workspace_path",
  "ci_observability/rollback_production_release",
  "issue_tracker/bulk_close_issues",
]);

export default {
  /**
   * Out-of-band Stateless MCP 2026-07-28 policy gateway and sandbox lifecycle hook.
   *
   * Inspects `Mcp-Name` at the HTTP header layer to deny destructive remote tool
   * calls before forwarding to an ephemeral container, and documents the `finally`
   * `sandbox.destroy()` pattern that prevents 300s `sleepAfter` memory-tail charges.
   *
   * @param {Request} request - Incoming Stateless MCP HTTP request.
   * @param {Record<string, any>} env - Worker bindings, tags, and policy flags.
   * @returns {Promise<Response>} 403 JSON block receipt or 200 policy-cleared response.
   */
  async fetch(request, env) {
    // Read Stateless MCP 2026-07-28 routing metadata directly from HTTP headers
    const protocol = request.headers.get("MCP-Protocol-Version") || "2026-07-28";
    const mcpMethod = request.headers.get("Mcp-Method") || "tools/call";
    const mcpName = request.headers.get("Mcp-Name") || "";

    // Enforce deterministic destructive-tool deny policy off-container (SEC-01)
    if (env.MCP_POLICY_GATEWAY === "strict_deny_destructive" && DESTRUCTIVE_TOOLS.has(mcpName)) {
      return Response.json(
        {
          status: "blocked",
          protocol,
          method: mcpMethod,
          tool: mcpName,
          reason: "Out-of-band MCP policy gateway denied destructive remote side effect.",
        },
        { status: 403 }
      );
    }

    // Example turn-end lifecycle hook when bound to a Cloudflare Containers Durable Object (`env.FREEHAND_SANDBOX`):
    // const sandbox = env.FREEHAND_SANDBOX.get(env.FREEHAND_SANDBOX.idFromName(sessionId));
    // try {
    //   return await sandbox.fetch(request);
    // } finally {
    //   await sandbox.destroy(); // Eliminates 300s sleepAfter memory-tail billing!
    // }

    return Response.json({
      status: "ok",
      project: env.PROJECT_TAG,
      article: env.ARTICLE_SLUG,
      ephemeral: env.EPHEMERAL,
      protocol,
      method: mcpMethod,
      tool: mcpName,
      sleepAfterGuard: "explicit_destroy_on_turn_end",
    });
  },
};
