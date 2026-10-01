# Phase 30 — Infrastructure & Production Preflight

This phase deliberately does not require provider credentials. It adds the controls needed before unattended deployment:

- host preflight for Python, FFmpeg/ffprobe, RAM, disk and Docker
- deterministic FFmpeg speed benchmark
- explicit resource-budget model for Shorts and long-form
- conservative zero-budget default until real provider quotas are verified
- Cloudflare Workers watchdog template for periodic health checks

## Current free-infrastructure facts

- Oracle Always Free A1 remains 2 OCPUs / 12 GB total in the home region. Oracle documents that an `out of host capacity` error means temporary lack of capacity; it does not guarantee immediate provisioning.
- Cloudflare Workers Free currently allows 100,000 requests/day and 10 ms CPU per invocation, which is sufficient for a lightweight watchdog, not media rendering.
- GitHub Actions remains useful as auxiliary CI; public-repository standard runners are free, while GitHub Free private repositories have 2,000 minutes/month.

These limits are treated as external facts, not hard-coded production quotas. Provider budgets must be populated from live account telemetry before production publishing is enabled.

## Preflight

```bash
python scripts/preflight.py --benchmark
```

A failed preflight should block production startup.
