# Phase 31 — Federated Free Compute + Shared Resource Pools

Phase 31 changes the architecture from a single-cloud-worker assumption to a federated pool.

## Compute pool

Workers register a node with:
- CPU
- RAM
- supported compute classes: `light`, `heavy`, `music`, `gpu`
- persistent/burst status
- heartbeat/health
- maximum heavy-job concurrency

Jobs carry a compute class. Workers claim only compatible jobs. This lets the controller remain lightweight while rendering/music jobs can be dispatched to separate machines later.

Recommended classes:
- `light`: controller, research, planning, analytics, publishing
- `heavy`: FFmpeg/video production
- `music`: hosted music API orchestration or self-hosted music workers
- `gpu`: optional future self-hosted GPU generation

GPU is **optional**. Hosted music-generation APIs use the provider's compute and therefore do not require a GPU on our side.

## Shared provider pools

Providers in the same resource pool are additive. For example:

`Gemini 40 units + Groq 60 units = 100 text units`

Separate pools remain independent constraints. A music pool can therefore limit original-song production without limiting Shorts.

Live provider capacity is only counted when the provider registry reports finite positive remaining capacity. Unknown/unverified capacity contributes zero.

## Current free-compute candidates

- Oracle Always Free A1: 2 OCPUs / 12 GB total in the home region. Capacity is dynamic and an out-of-host-capacity error means the requested shape is temporarily unavailable.
- Google Cloud Free Tier: one e2-micro VM per month, with 30 GB standard persistent disk and 1 GB/month outbound transfer under the stated free-tier conditions.
- Google Cloud Run: request-based free allowance includes 180,000 vCPU-seconds, 360,000 GiB-seconds RAM and 2 million requests/month; suitable for burst/stateless workers, not a permanent media VM.
- AWS: current free/trial compute varies by account age and includes time-limited options. It is treated as burst/temporary capacity unless the account's actual free entitlement is verified.
- Azure: new-account free services include time-limited VM allowances. Treat as temporary capacity unless verified for the account.
- GitHub Actions: public repositories can use standard hosted runners free; GitHub Free private repositories have 2,000 minutes/month. Use as burst/CI compute, not as the persistent controller.
- Cloudflare Workers Free: 100,000 requests/day and 10 ms CPU/invocation. Use as watchdog/control-plane auxiliary, not rendering.

These external limits are not hard-coded as guaranteed production capacity. Account-side availability and terms must be verified before a node is enabled.

## Music

The architecture supports hosted music-generation APIs through `http_music`. The provider is accepted for monetized production only when its registry entry is explicitly marked `commercial_ok`. No GPU is required for hosted generation.

Self-hosted music generation remains an optional `gpu` worker path rather than a prerequisite.

## Deployment rule

Do not publish automatically until:
1. at least one persistent controller is healthy;
2. provider capacity is populated from verified account telemetry;
3. every production asset passes the commercial-license gate;
4. YouTube OAuth/API project requirements are satisfied;
5. the multi-node burn test passes.
