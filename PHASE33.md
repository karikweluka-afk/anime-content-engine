# Phase 33 — Real Provider & Infrastructure Onboarding

Phase 32 established the conservative YouTube rights/policy gate. Phase 33 adds the pieces needed to move from simulation to real infrastructure without assuming that any free service is commercially approved.

## Implemented

- YouTube uploader now sends `status.selfDeclaredMadeForKids` and `status.containsSyntheticMedia` from the publish metadata.
- Added `scripts/provider_probe.py` for credential-only checks and optional one-request live validation.
- Added a GCP controller deployment template for an e2-micro class controller.
- Kept heavy rendering out of the controller path; compute workers remain federated and class-aware.
- Cloudflare watchdog response now returns structured JSON.

## Current external facts verified 29 Sep 2026

- Google Cloud lists one e2-micro VM/month as an Always Free Compute Engine allowance for eligible customers. [Official source](https://cloud.google.com/free)
- Cloudflare Workers Free currently allows 100,000 requests/day and 10 ms CPU/invocation. [Official source](https://developers.cloudflare.com/workers/platform/limits/)
- GitHub Actions standard runners are free for public repositories; GitHub Free private repositories have 2,000 minutes/month. [Official source](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
- OpenRouter's current Free plan lists 25+ free models and 50 requests/day. [Official source](https://openrouter.ai/pricing/)
- Brave Search currently advertises $5 of free monthly credits. [Official source](https://brave.com/search/api/)
- Groq publishes per-model free-plan rate limits and exposes remaining/reset headers. [Official source](https://console.groq.com/docs/rate-limits)
- ElevenLabs states its Free plan is non-commercial; paid plans provide commercial usage rights. It therefore remains `requires_review` rather than a zero-cost publish provider. [Official source](https://elevenlabs.io/terms-of-use)
- YouTube's Data API supports `status.containsSyntheticMedia` and `status.selfDeclaredMadeForKids` on video insertion/update. [Official source](https://developers.google.com/youtube/v3/docs/videos)
- YouTube currently states that uploads from unverified API projects created after 28 July 2020 are restricted to private viewing until the project passes the required audit. [Official source](https://developers.google.com/youtube/v3/docs/videos/insert)

## Not yet claimed

A provider is not promoted to `commercial_ok` merely because its API is free. Terms, output rights, rate limits, account eligibility, and intended monetized use must be verified first. The engine blocks publishable work when those fields remain unknown.

## User-side gates

The remaining account actions are: create/verify the cloud controller account/resource, create the Google OAuth Desktop client, authorize the YouTube channel, and supply approved provider credentials through secret storage. Never paste passwords, OAuth refresh tokens, or private keys into chat.
