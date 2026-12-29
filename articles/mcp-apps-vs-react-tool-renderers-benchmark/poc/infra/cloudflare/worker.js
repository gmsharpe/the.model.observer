/**
 * Cloudflare Worker SSE edge proxy enforcing nested SaaS/LMS CSP
 * `frame-ancestors` and CHIPS `Partitioned` session cookies (~0 ms cold start).
 * Billed on active CPU-ms only; upstream SSE LLM/RAG idle wait is unbilled.
 *
 * @param {Request} request - Incoming client SSE stream request.
 * @param {{ ALLOWED_PARENT_ORIGIN?: string, EPHEMERAL_PROJECT_TAG?: string }} env - Worker bindings.
 * @returns {Promise<Response>} Hardened SSE stream response with CHIPS & CSP headers.
 */
export default {
  async fetch(request, env) {
    // Allowlist the exact parent SaaS or LTI 1.3 LMS origin (never wildcard '*').
    const parentOrigin = env.ALLOWED_PARENT_ORIGIN || "https://lms-portal.example";
    const headers = new Headers({
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache",
      "Content-Security-Policy": `frame-ancestors 'self' ${parentOrigin}; default-src 'self'`,
      // Partitioned (CHIPS) keeps auth cookies alive inside third-party embedded iframes.
      "Set-Cookie": "mcp_sid=edge_demo; HttpOnly; Secure; SameSite=None; Partitioned; Path=/",
      "X-PoC-Tag": env.EPHEMERAL_PROJECT_TAG || "medium-poc:ephemeral=true",
    });

    const payload = [
      `data: ${JSON.stringify({ method: "ui/notifications/tool-input-partial", toolCallId: "call_edge_01" })}\n\n`,
      `data: ${JSON.stringify({ method: "tools/result", toolCallId: "call_edge_01", status: "ok" })}\n\n`,
    ].join("");

    return new Response(payload, { status: 200, headers });
  },
};
