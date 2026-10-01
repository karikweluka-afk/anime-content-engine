export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(check(env));
  },
  async fetch(request, env) {
    return new Response(JSON.stringify({ok:true, service:"anime-engine-watchdog"}), { status: 200, headers:{"content-type":"application/json"} });
  }
};

async function check(env) {
  if (!env.ENGINE_HEALTH_URL) return;
  const headers = env.WATCHDOG_TOKEN ? { "x-watchdog-token": env.WATCHDOG_TOKEN } : {};
  try {
    const r = await fetch(env.ENGINE_HEALTH_URL, { headers, signal: AbortSignal.timeout(8000) });
    if (!r.ok) console.error(`engine health ${r.status}`);
  } catch (err) {
    console.error(`engine health failed: ${err}`);
  }
}
