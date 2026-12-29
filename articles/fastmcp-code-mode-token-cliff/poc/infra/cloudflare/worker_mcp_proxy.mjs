export default {
  async fetch(request, env) {
    return new Response(JSON.stringify({
      ok: true,
      mode: "fastmcp_edge_proxy",
      article: env.ARTICLE_SLUG
    }), { headers: { "content-type": "application/json" } });
  }
};
