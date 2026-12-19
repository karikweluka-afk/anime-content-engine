# Anime Content Engine

Modular cloud-oriented automation engine for anime/manga Shorts and character-driven music production.


## Current architecture and production direction (December 2026)

The current system direction is **SYSTEMA ULTIMUM** with Oracle as the persistent control plane and a temporary Kaggle dual-T4 execution environment: GPU 0 is reserved for ACE-Step 1.5 music generation, GPU 1 for 2D animation generation, and CPU/FFmpeg for deterministic assembly. The two GPUs have separate 14.56 GB VRAM pools; they are not one combined device. Kaggle outputs must be checkpointed and exported to durable storage because sessions are temporary.

**Current source of truth:** [Distributed production architecture](docs/current-production-architecture.md). This supersedes older DEAD SERVER / rigged-2D creative and deployment assumptions where they conflict with the current series direction. The architecture document distinguishes validated hardware facts from components that still require integration and end-to-end testing.

Publishing target is fully automatic after automated rights, copyright, platform-policy, audience, synthetic-media disclosure, integrity and quality checks pass. No manual approval workflow is intended. A failed or inconclusive automated check holds the item and prevents upload. Do not interpret this target as proof that the current code has already completed the migration; see the architecture document's implementation gaps.

## DEAD SERVER — full 2D character animation

The Anime Villain original series now has a separate rigged 2D character-animation path. It uses reusable articulated undead, holy knight, holy maiden and princess puppets, with animated movement, combat poses, weapons, magic effects, scene backgrounds, speech panels, narration and timed subtitles. The local renderer uses Pillow and FFmpeg and bypasses per-shot hosted image generation.

See [the rigged 2D animation design](docs/rigged-2d-animation.md) and [the DEAD SERVER creative bible](docs/dead-server-creative-bible.md).

The 2D cutout approach is selected over 3D for the first production season because the recurring cast and locations can be reused with lower asset-creation and cloud-rendering costs. It is actual articulated character animation, but deliberately not represented as studio hand-drawn frame-by-frame anime. A dedicated art pass is still required to replace the initial procedural vector-like character parts with refined production assets.

Remote free text providers require explicit provider-specific confirmation and are capped by an application-level UTC daily request limit. Unknown provider timeouts retain their quota reservation. Paid generation remains blocked. Payout entries are manual operator attestations with evidence references; the application does not independently verify platform payments. All generated episodes remain in human review and animated Shorts remain opt-in.

## Phase 16 — deterministic production pipeline

The engine now has an end-to-end short-production layer while keeping expensive generation behind the shared provider pool.

Pipeline:

`release → research → script → asset generation → captions → FFmpeg → media QA → ready_to_publish`

The production engine persists a manifest for every content item, including generated media paths, state, and QA results. It can resume from persisted state after a process restart.

Deterministic work is kept out of the AI resource pool: filesystem handling, caption timing, manifest persistence, rendering, media probing, and QA use local code/FFmpeg.

The included TTS/image adapters are deterministic test adapters. Real hosted providers remain pluggable and are not required for the test suite.

## Hardening guarantees

- SQLite foreign-key enforcement on every connection.
- Atomic provider quota reservation under concurrent load.
- Provider quota reset at configured reset times.
- Capacity updates preserve telemetry when only health/error state changes.
- Provider cooldown and recovery state are persisted.
- Shared-pool ordering can be controlled with `pool_priority`.
- Provider usage reservations/results are written to a durable usage ledger.
- Worker leases and heartbeats prevent legitimate long-running jobs being requeued as stale.
- Non-retryable handler failures are not retried.
- Production state is persisted in `content_items` and recovered after restart.
- Production manifests are persisted independently and survive restarts.
- Content IDs are constrained to the production work directory.
- Asset deduplication includes asset type.
- Publication idempotency is enforced by `(content_item_id, platform)`.
- Official release monitors establish a first-run baseline by default.
- RSS parsing handles XML namespaces.
- Fractional chapter/episode numbers are preserved.
- AniList catch-up is bounded.
- Subtitle timestamps correctly roll over at 60 seconds.
- Test TTS/image/music outputs are valid media artifacts.
- Job endpoints require `ACE_API_KEY`; health remains public.

## Testing

The original Phase 16 baseline recorded 41 passing tests at that stage. The current expanded suite is larger; do not treat that historical count as a current green build. Check the latest GitHub Actions run before release.

A concurrent end-to-end production stress test also produced multiple Shorts simultaneously without oversubscribing the configured TTS/image resource pools.

Real provider connections should still be introduced through provider-specific contract tests and documented live quota telemetry before unattended production is enabled.

## Run

```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt
pytest -q
uvicorn app.main:app --host 127.0.0.1 --port 8080
```

Set `ACE_API_KEY` before exposing the job API.

## Phase 17 — real provider and autonomous worker layer

Real provider adapters are now available for ElevenLabs TTS, PlayHT TTS, and ACE-Step 1.5 music generation. A configurable HTTP image adapter is also included. Providers remain subject to the commercial-license gate; a provider marked `requires_review` is not used for publishable work until explicitly approved in configuration.

The durable worker chains:

`release event → content plan → research → script → production → YouTube publication`

Each stage is a persistent queue job. A process restart therefore resumes from the last completed stage rather than starting the whole pipeline over.

The YouTube publisher uses Google's OAuth refresh-token flow and the official resumable upload endpoint. For production, use a Google OAuth Desktop client and run `scripts/youtube_auth.py` once locally, then store the resulting refresh token as a secret. YouTube's current API documentation notes that uploads from unverified API projects created after July 28, 2020 are restricted to private viewing until the project passes the required audit. citeturn0search5

ACE-Step is integrated as an external HTTP service rather than bundled into the main CPU worker. Its current API is asynchronous (`release_task` → `query_result` → audio download), which the adapter handles automatically. citeturn0search0

## Phase 18 autonomous runtime

The worker now owns the persistent scheduler as well as queue processing. It periodically polls configured metadata-only release monitors, plans newly detected content, and collects YouTube Analytics data when `YOUTUBE_CHANNEL_ID` and an OAuth token with `yt-analytics.readonly` are configured. Analytics are stored in `youtube_analytics_daily` and can be used by later planning/feedback stages.

## Phase 21 — Content Intelligence

Release events are classified deterministically from release metadata and collected source evidence. The classifier can identify focused angles such as revelations, fights, power-ups, deaths, character events and lore, or fall back to a complete recap. It persists an auditable analysis and spoiler level. The planner uses this to choose between `chapter_summary`/`episode_summary` and `big_moment`; the research stage refreshes the classification after new evidence arrives.

The classifier does not invent plot facts. It is deliberately deterministic so the system can later add an optional LLM classifier as an additional evidence-producing provider without making the core decision path opaque.

## Phase 22: evidence-grounded script generation

Script generation now requests structured JSON containing the narration plus a claim-level evidence map. Each material claim must reference stored source IDs or fact IDs. Unknown evidence identifiers and leaked citation markers are rejected. Legacy plain-text provider responses are retained only as explicitly unverified drafts; production publication is blocked when `REQUIRE_SCRIPT_EVIDENCE=1` (the production default).

The database persists script revisions, source IDs, claim mappings, angle, spoiler level, QA issues, and individual claim rows so a restart does not lose editorial provenance.

## Current content planning and monthly music automation

Every eligible anime/manga release now produces its full episode/chapter recap. When source evidence supports a distinct high-value angle (fight, character focus, revelation, power-up, death or lore), the planner also creates a separate focused Short. Both outputs share the same source event and evidence package, but have independent scripts, production state and publication review. Planning is deterministic and idempotent.

Monthly genre jobs rank published music by lifetime public YouTube views and compile distinct tracks only. They also queue a companion YouTube playlist from the same ranked selection. Companion playlists default to **private**; set `MUSIC_MONTHLY_PLAYLIST_PRIVACY` to `unlisted` or `public` only when that publication behavior is intended. Playlist creation is idempotent and can proceed when a genre has enough tracks for a playlist but not enough runtime for a 30-minute video mix.

## Phase 26 — long-form music system

The long-form side now has its own persistent pipeline instead of being a placeholder around the Shorts renderer.

Character-first workflow:

`character profile → musical direction → original lyrics → music generation → audio QA → artwork → 16:9 visualizer → final QA → YouTube publication`

Persistent tables now store:

- character profiles and their musical direction
- generated songs and provider provenance
- long-form video artifacts and durations
- compilation outputs

The character model deliberately separates personality, story, relationships, emotional state and aesthetic from genre. The `MusicDirector` derives the musical direction from those attributes, so genre is an output of the character brief rather than the primary selector.

The system can also generate original lyrics through the shared text-generation resource pool. Lyrics prompts explicitly prohibit copying canon dialogue or existing lyrics.

Long-form rendering uses FFmpeg in 16:9 and validates the actual rendered duration with `ffprobe`. Generated artwork is stored as a typed asset, and long-form videos can be assembled into deterministic compilations.

The worker now exposes durable `plan_music` and `produce_music` jobs. `plan_music` turns stored character profiles into persistent music content items; `produce_music` generates lyrics, music, artwork, renders the video, runs QA, and queues YouTube publication.

Hosted music/TTS/image/text providers remain subject to the existing commercial-license gate. Providers marked `requires_review` are not silently treated as commercially approved.

## Phase 26 testing

The expanded suite contains **85 passing tests**, including character-profile persistence, song/audio validity, thumbnail generation, 16:9 rendering, compilation, lyric generation, content-ID persistence, concurrent song generation, and the complete earlier regression suite.

## Phase 30 — Infrastructure & Production Preflight

Before unattended cloud deployment, run `python scripts/preflight.py --benchmark`. The preflight checks the host and a deterministic FFmpeg render. Production capacity is calculated from verified provider budgets rather than guessed free-tier limits. A Cloudflare Workers watchdog template is included under `deploy/cloudflare/`.

## Phase 31

The engine now supports federated compute workers and additive shared resource pools. See `PHASE31.md`.


## Phase 33 — Real infrastructure onboarding

Phase 33 adds provider diagnostics, YouTube compliance metadata, and a GCP controller deployment template. See `PHASE33.md`.

Run `python scripts/provider_probe.py` to check which configured adapters have credentials loaded. Add `--live` only after credentials are configured; it sends one minimal request to each credentialed provider.


## Character-driven music operations

The authenticated API exposes the long-form music catalog and production queue:

- `GET /music/characters` — list character profiles.
- `POST /music/characters` — create or update a character profile.
- `POST /music/plan?limit=3` — enqueue production for profiles that do not already have a release.
- `POST /music/plan?limit=3&force=true` — deliberately generate a new version for existing profiles.
- `GET /music/releases` — inspect generated songs, videos, and release status.
- `POST /music/compile` — combine 2–50 rendered music videos into a long-form compilation.
- `GET /music/compilations` — inspect compilation status.
- `POST /music/playlists` — create a YouTube playlist from 1–50 already-published music releases.
- `GET /music/playlists` — inspect playlist creation and item-insertion status.

Authenticated API routes require `X-API-Key: $ACE_API_KEY`. The no-cost `procedural-music` provider is configured locally and needs no API key, GPU, subscription or hosted quota; it generates instrumental tracks only. Music scheduling remains disabled by default. After deployment, create and review the character profiles and test a sample, then set `MUSIC_ENABLED=1`; configure `MUSIC_POLL_SECONDS` and `MUSIC_BATCH_LIMIT` as needed. This does not enable paid providers. Set `MUSIC_REPEAT_RELEASES=1` to generate a new version for existing character profiles on each scheduled pass; the default `0` creates only the first release per profile.

Example profile request:

```json
{
  "character": "Example character",
  "anime": "Example series",
  "personality": "Reserved, analytical and determined",
  "story": "A concise description of the character's motivations and conflicts",
  "relationships": "Important relationship dynamics",
  "emotional_state": "Isolation and resilience",
  "aesthetic": "Dark cinematic atmosphere",
  "musical_direction": "Original underground trap with distorted 808s and orchestral textures"
}
```

### Human review and publication

Chapter/episode summaries and character-inspired music are held for human rights review before upload. Character names, source-series references, manga/anime plot expression, generated likenesses, and artwork can raise copyright, trademark, likeness, or derivative-work questions. A provider's commercial-use terms do not grant rights to an anime character or franchise.

- `GET /review/pending` — list completed releases waiting for human review.
- `POST /review/{content_id}` — approve, reject, or hold a release. Approval requires a reviewer, an explicit audience classification, a rights status (`original` or `cleared`), and a meaningful rights-evidence note. If realistic altered/synthetic content requires disclosure, approval also requires that disclosure to be confirmed.
- `GET /review/publications/stuck` — inspect uploads whose final YouTube outcome is uncertain.
- `POST /review/publications/{content_id}/reconcile` — confirm an ambiguous upload as completed (with its YouTube video ID) or confirm it was not uploaded and safely queue a retry.

An approval is a recorded human attestation, not legal verification by the engine. Only approve material when you have a defensible basis for the rights and platform-policy decisions. A provider's commercial-use terms do not grant rights to third-party characters or franchises.


## Optional image-generation provider

An OpenAI-compatible Pollinations image adapter is configured at `https://gen.pollinations.ai/v1/images/generations`. Set `POLLINATIONS_API_KEY` to a secret key from the provider. The adapter accepts the OpenAI-style `data[0].b64_json` response as well as direct image bytes or URL responses.

It is deliberately registered as `requires_review` and `cost_tier: paid`, so it is also blocked by the default-off budget guard. The provider's current API uses secret keys and model/provider-specific terms; a free allowance or a model being listed in the catalog is not proof of commercial-use rights. Review the selected model's upstream license and account terms before changing its `license_status` to `commercial_ok`. See the [Pollinations API documentation](https://gen.pollinations.ai/docs) and its [Terms of Service](https://github.com/pollinations/pollinations/blob/main/pollinations.ai/public/legal/TERMS_OF_SERVICE.md).


## Oracle Cloud unattended deployment

On an Ubuntu Oracle instance, keep the API and autonomous worker as separate systemd services so queue processing and release polling continue when a local laptop is off:

```bash
cd /home/ubuntu/anime-content-engine
nano .env
# Set ACE_API_KEY and any approved provider / YouTube credentials.
bash deploy/oracle/install.sh
```

The installer installs FFmpeg, creates the virtual environment, initializes SQLite, and enables `anime-engine-api.service` plus `anime-engine-worker.service`. The API binds to `127.0.0.1:8080` by default; use an SSH tunnel for administration rather than exposing the unauthenticated health/API port directly. The worker defaults to one concurrent job to reduce memory pressure on small Always Free instances.

Check services with:

```bash
sudo systemctl status anime-engine-api anime-engine-worker
sudo journalctl -u anime-engine-worker -f
curl http://127.0.0.1:8080/health
```

This installer is a deployment artifact only; it does not change a running server until you execute it.


Human review example:

```json
{
  "decision": "approve",
  "reviewer": "channel-owner",
  "notes": "Reviewed script, visuals, audience classification and source provenance.",
  "rights_status": "original",
  "rights_evidence": "Describe why this release is original or identify the actual license/permission.",
  "audience_classification": "not_made_for_kids",
  "privacy_status": "private",
  "ai_disclosure_required": false,
  "ai_disclosed": false
}
```


## No-quota media fallbacks

The provider pool now includes two local fallbacks so a missing hosted API key or exhausted external quota does not automatically stop Shorts production:

- `espeak-local` uses the system `espeak-ng` executable to create WAV narration without an API key or generation quota. It is intentionally the lowest-priority voice provider. Its voice is formant-based and noticeably more robotic than neural TTS; configure `ESPEAK_VOICE` and `ESPEAK_SPEED`, or approve a higher-quality hosted TTS provider in `config/providers.yaml`.
- `procedural-art` uses Pillow to create original abstract manga/editorial backgrounds locally. It has no external quota and avoids depicting named characters, costumes, logos, or recognizable scenes. It is a deterministic visual fallback, not an AI diffusion model.

The Oracle installer installs `espeak-ng`; Pillow is installed from `requirements.txt`. Hosted providers remain higher priority when their commercial-use status is explicitly approved.


## Free text-generation route

The configured `openrouter-gemma4-free` provider pins `google/gemma-4-26b-a4b-it:free`, rather than the changing `openrouter/free` model pool. Gemma 4 is published under Apache-2.0; OpenRouter currently lists this exact model variant at zero token price. The free endpoint is rate-limited (currently 20 requests/minute and 50 requests/day before the account has purchased credits), so treat the quota as a ceiling, not a guaranteed service level. The generic `openrouter-free`, Gemini, and Groq entries remain `requires_review` because their model/provider terms or free-tier data policies depend on the selected endpoint. Review the exact model and provider terms before enabling them as commercial fallbacks.


## Long-form music generation and no-cost fallback

The music pool now includes `procedural-music`, an original local instrumental synthesizer built with the Python standard library and FFmpeg. It composes chord beds, bass, melodic motifs and synthesized percussion from the character's musical direction. It uses no external samples, soundfonts, model weights, hosted API, API key, quota or GPU. It is an instrumental fallback, not a vocal-song generator; when it is the highest-priority approved provider, the worker skips lyric-generation calls rather than generating unused lyrics. Audio provenance records the synthesis method, BPM, deterministic seed and instrumental status.

The procedural provider is marked `commercial_ok` because it synthesizes original audio without third-party recordings or model weights. This does not clear rights to anime characters, series names, franchise-derived themes, artwork or other third-party material. Existing human rights review remains mandatory. The fallback has priority 1000, so any explicitly approved higher-priority music provider is tried first. ACE-Step external compute and hosted paid music generation remain disabled; `ALLOW_PAID_PROVIDERS=0` remains the default. `MUSIC_ENABLED=0` remains the safe scheduling default and must be deliberately enabled after deployment and profile review.

The local synthesizer produces instrumental tracks only. For vocal songs, use a music provider whose exact account plan, API terms and commercial-output licence have been reviewed. Do not treat an open-source code licence as automatic permission for every model checkpoint or generated output. See [procedural music operations](docs/procedural-music.md).


Compilation request example:

```json
{
  "content_ids": ["music-example-character-a", "music-example-character-b"],
  "title": "Dark Anime Character Themes — Volume 1",
  "description": "An original music compilation. Track credits and rights information are reviewed before upload."
}
```

Compilations are also held for human rights and audience review before YouTube upload.


## Paid-provider safety guard

Potentially billable search, LLM, image, TTS and music providers carry `cost_tier: paid`; ACE-Step carries `cost_tier: external_compute`. The provider manager does not attach these adapters unless `ALLOW_PAID_PROVIDERS=1`. The default is `0`, and the Eleven Music and ACE-Step music entries are additionally disabled in provider configuration. Enabling a paid provider therefore requires multiple deliberate configuration changes; no paid API or external GPU job should run by default.

An Eleven Music adapter is retained for future use, but it is disabled and requires a paid subscription plus a separate commercial-rights review. It is not part of the no-cost baseline.


## Free and low-cost text-generation fallbacks

When the free OpenRouter Gemma 4 quota is exhausted, `groq-gpt-oss-20b` provides a second hosted route using `openai/gpt-oss-20b`. Groq offers a Free tier; upgrading to its Developer tier requires a payment method and changes the service to pay-as-you-go. The GPT-OSS model is Apache-2.0 and may be used commercially subject to the model usage policy. On the paid Developer tier, Groq currently lists 30 requests/minute and 1,000 requests/day for this model, with published pricing around $0.075 per million input tokens and $0.30 per million output tokens. Do not assume those Developer-tier limits or prices describe the Free tier: check the account's live [rate limits](https://console.groq.com/docs/rate-limits) and [billing FAQ](https://console.groq.com/docs/billing-faqs). The model license is documented by [OpenAI](https://help.openai.com/en/articles/11870455-openai-open-weight-models-gpt-oss).

The router can fall through to Groq after an OpenRouter rate-limit response when both API keys are configured. Groq states that inputs and outputs may be retained for 30 days unless eligible zero-data-retention controls or another agreement applies; these prompts contain public-source research and original scripts, not secrets. See the [Groq data-retention FAQ](https://trust.groq.com/faq).


## YouTube OAuth bootstrap (Windows PowerShell)

Do the one-time Google OAuth consent locally, not on the Oracle server:

1. In Google Cloud, enable **YouTube Data API v3** and **YouTube Analytics API**, configure the OAuth consent screen, and create a **Desktop app** OAuth client.
2. In PowerShell, from the repository root, set the client credentials and run the bootstrap:

```powershell
$env:GOOGLE_CLIENT_ID = "your-desktop-client-id"
$env:GOOGLE_CLIENT_SECRET = "your-desktop-client-secret"
python scripts/youtube_auth.py
```

3. Complete consent in the browser. The script writes `data/secrets/youtube_token.json`.
4. Copy only the `refresh_token` value into `YOUTUBE_REFRESH_TOKEN` in the Oracle `.env` file using a secure method. Do not commit the token file or send credentials in chat. The cloud worker refreshes access tokens automatically.

The OAuth bootstrap requests YouTube's `youtube.force-ssl` scope plus read-only YouTube Analytics. This scope supports video uploads and playlist creation. If you previously authorized only `youtube.upload`, run the bootstrap again and grant the additional permission; update the cloud refresh token securely.


To open the local API documentation from Windows without exposing port 8080 publicly, keep an SSH tunnel open in PowerShell:

```powershell
ssh -L 8080:127.0.0.1:8080 ubuntu@<ORACLE_PUBLIC_IP>
```

Then open `http://127.0.0.1:8080/docs` in the Windows browser. The same tunnel can be used to call the authenticated music and human-review endpoints.


### Research without paid web search

The release monitor stores source URLs from configured Manga Plus, VIZ and AniList adapters. Research fetches those linked pages directly before considering web search. If no approved search provider is available, it does not call a paid search API. The fact extractor must still produce at least three source-backed facts; otherwise the content item is marked `research_blocked` and script generation stops. This intentionally prefers a held item over an unsupported chapter/episode recap. Brave Search is treated as potentially billable and remains behind the default-off budget guard.

Use `GET /research/blocked` to inspect items held for insufficient evidence and `POST /research/{content_id}/retry` after new official sources become available.


### YouTube music playlists

Create a playlist only from releases that have already been published to YouTube. The API rejects unpublished or failed releases rather than creating an incomplete playlist. Playlist creation and item insertion are durable jobs; item membership is checked against YouTube before insertion so a retried job does not duplicate entries.

Example request:

```json
{
  "content_ids": ["music-example-character-a", "music-example-character-b"],
  "title": "Anime Villain Themes — Volume 1",
  "description": "Original character-inspired tracks.",
  "privacy_status": "unlisted"
}
```

Use `GET /music/playlists` to monitor the remote playlist ID and per-video insertion state. If playlist creation has an ambiguous network outcome, the engine marks it `creation_unknown` and refuses to create a duplicate. Find the playlist in YouTube Studio, verify that it belongs to the channel, then submit its ID to `POST /music/playlists/{playlist_id}/reconcile` to resume adding videos safely.


### YouTube playlist quota and crash recovery

YouTube Data API playlist creation and playlist-item insertion each cost 50 quota units; listing playlist items costs 1 unit per request. A playlist containing 50 videos therefore costs up to 2,550 units before pagination or retries. The default project allocation is 10,000 units/day for most methods, separate from dedicated upload and search buckets. Monitor quota usage in Google Cloud Console before increasing batch sizes. See the [official quota table](https://developers.google.com/youtube/data/determine_quota_cost).

The engine marks a playlist `creating` before sending the remote create request. If a worker exits during that request, the recovered job moves the record to `creation_unknown` instead of risking a duplicate playlist. Verify the result in YouTube Studio and use the reconcile endpoint. For a definitive failure or a partially populated playlist, correct the underlying issue and use the retry endpoint.


### YouTube publishing operations

See [YouTube publishing and quota guidance](docs/youtube-publishing.md) before completing OAuth or enabling unattended uploads.
