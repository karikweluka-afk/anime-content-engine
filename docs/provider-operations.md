# Provider operations and free-tier limits

The provider router is designed to prefer approved free inference and fall back when a provider is rate-limited. Free plans are quotas, not guaranteed capacity or an SLA; the provider's current console and terms take precedence over these notes.

## Current text-generation routes

1. **Gemini API** — `gemini-3.6-flash`. The API currently lists this model on its Free tier, but access and quotas are project-specific and can change. The adapter is enabled only after `GEMINI_FREE_TIER_CONFIRMED=1`; the key must remain on the unpaid Free tier. Gemini's unpaid-service terms allow Google to use prompts and responses to improve its products and permit human review. Do not send personal, confidential, or sensitive data. Use the API only for the professional/business purpose permitted by Google's terms, and verify the model is available to the project before enabling it. See [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing), [API terms](https://ai.google.dev/gemini-api/terms), and [available regions](https://ai.google.dev/gemini-api/docs/available-regions).
2. **OpenRouter** — `google/gemma-4-26b-a4b-it:free`. The model is listed as a free variant and Gemma 4 is published under Apache 2.0. The OpenRouter free-model limit is 20 requests/minute and 50 requests/day for accounts with fewer than USD 10 in lifetime purchased credits; the daily limit rises to 1,000 after the threshold. Since the project is intended to remain no-spend, plan around the lower 50/day cap. Failed attempts count against that cap.
3. **Groq** — `openai/gpt-oss-20b`. Groq offers a Free tier, but the API can become metered on the Developer tier and the engine cannot inspect the account's billing tier. Groq therefore remains disabled until the owner verifies the account is on Free and sets `GROQ_FREE_TIER_CONFIRMED=1`. Its published model rate-limit table is for Developer, not Free; do not assume those numbers apply. The engine reads request quota/reset headers when returned and uses `Retry-After` cooldowns for throttling.

The model license and the inference host's API terms are separate. Apache 2.0 permits commercial use of Gemma 4 weights, but it does not grant rights to third-party story material, source images, music, or trademarks.

## Routing and quota recovery

- Gemini has the highest text-provider priority; OpenRouter is next; Groq is the fallback only after the owner explicitly confirms the account is on the no-cost Free tier. Each remote free provider also has an application-level daily request cap.
- A 429 response is treated as transient. The router honors `Retry-After` or the provider's reset header, marks the provider temporarily degraded, and returns it to service after the cooldown/reset.
- Groq request quota is reconciled from its response headers. Token ceilings are enforced by upstream 429 responses; the router honors `Retry-After`, cools down the provider, and tries the next eligible provider.
- OpenRouter free variants do not include successful-response rate-limit headers. On 429, the engine parses OpenRouter's `X-RateLimit-Reset` Unix-millisecond timestamp.
- Do not create extra API keys to evade limits. OpenRouter's limits are account/global, and Groq's are organization-level.
- Check the OpenRouter key metadata endpoint and provider consoles before a large batch. Do not add credits or upgrade a plan unless the owner explicitly approves spending.

## Other capabilities and hard stops

- Local eSpeak NG is the no-API-cost narration fallback. It is synthetic speech, not a voice clone. ElevenLabs Free has no commercial license; the Starter plan adds a commercial license. Keep ElevenLabs blocked for monetized/publishable output unless a commercial-use plan and the applicable voice/output rights are explicitly approved. See [ElevenLabs pricing](https://elevenlabs.io/pricing) and [API pricing](https://elevenlabs.io/pricing/api).
- Procedural artwork is the no-API-cost image fallback. It is not a substitute for licensed anime artwork.
- Brave Search is an optional prepaid search integration. Its current Search plan advertises $5 monthly credits but requires activating a plan and adding a payment card; it remains blocked by default. Do not activate it unless the owner explicitly accepts the card requirement and possible charges after credits. The research pipeline can fetch configured official source URLs directly.
- **Long-form music has a no-quota local fallback:** `procedural-music` synthesizes original instrumental audio with Python's standard library and FFmpeg. It uses no hosted service, API key, quota, GPU, external samples, soundfonts, or model weights. It creates synth pads, bass, melodic motifs and percussion; it does not generate vocals. It is registered as the lowest-priority music provider and can run without paid-provider access.
- Music scheduling remains disabled by default (`MUSIC_ENABLED=0`) so the owner can first review character profiles, generated samples and the desired cadence. Once configured, enabling the schedule does not enable paid services: keep `ALLOW_PAID_PROVIDERS=0`. The publication review gate still holds each release for owner approval.
- Paid Eleven Music and external GPU/ACE-Step compute remain disabled. Vocal songs require a separately reviewed provider, account plan, API terms and commercial-output licence; there is no verified permanently free hosted vocal-music API in this configuration.
- Research- or script-blocked items are reconsidered automatically when a text provider becomes available or linked source content changes. They are not retried hourly when neither input changes.
- The engine blocks publication when source evidence, rights status, commercial asset licensing, or YouTube policy review is insufficient. A model's license does not clear copyrighted anime/manga material.

## Owner configuration

Set provider keys only in the server-side `.env` file. Never commit them, paste them into chat, or place them in GitHub Actions logs. Keep `ALLOW_PAID_PROVIDERS=0` unless the owner explicitly authorizes a budget. Run `python scripts/provider_probe.py` for a local credential-presence report; avoid `--live` during routine checks because live probes consume quota.

## Conservative usage accounting

The router refunds a reservation only when an adapter raises `ProviderError(consumed=False)`,
which is an explicit assertion that the provider did not consume the request. An unclassified
exception (for example, a connection drop after submission) is treated as an ambiguous outcome:
the reservation stays consumed and the provider is marked degraded. Likewise, a successful
response with missing or zero usage telemetry consumes the reserved units instead of silently
refunding them. This deliberately favors quota/spend safety over optimistic capacity estimates.
