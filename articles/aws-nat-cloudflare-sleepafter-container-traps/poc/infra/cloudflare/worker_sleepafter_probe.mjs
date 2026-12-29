export default {
  async fetch(request, env) {
    return new Response(JSON.stringify({
      ok: true,
      article: env.ARTICLE_SLUG,
      explicit_destroy: env.EXPLICIT_DESTROY === "true"
    }), { headers: { "content-type": "application/json" } });
  }
};
