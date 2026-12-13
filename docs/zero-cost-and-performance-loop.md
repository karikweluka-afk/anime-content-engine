# Zero-cost operation and audience-performance loop

## Cost policy

The default production path is designed for **zero provider spend**:

- 2D puppet animation is rendered locally with Pillow and FFmpeg. It does not call an image or video generation API for each scene and does not require a GPU.
- Local eSpeak handles narration. Procedural artwork and procedural instrumental music are local adapters.
- Remote text-generation providers are usable only when their configured cost tier is explicitly `free`, their commercial-use status is approved, and the operator sets the provider's explicit free-tier confirmation variable.
- An optional local Ollama provider can run Qwen2.5 1.5B Instruct on CPU. Its model card lists Apache-2.0 licensing. It needs a one-time model download and enough RAM/disk, but no per-request API charge. Run `bash scripts/setup_ollama.sh`, then set `OLLAMA_ENABLED=1` and `OLLAMA_API_KEY=ollama-local`. CPU generation is slower and the small model is less capable than larger hosted free models.
- Remote free-tier requests are capped by `FREE_PROVIDER_DAILY_REQUEST_LIMIT` (default 3 per provider per UTC day). The animation runner also maintains its own conservative cap.
- Providers with missing/unknown cost tiers, paid tiers, or external-compute requirements are disabled. The legacy `ALLOW_PAID_PROVIDERS` variable cannot override this.
- Paid generation must remain disabled until the router can reserve a USD estimate before a request, reconcile actual provider charges, and enforce the 30% of settled-payout ceiling. The current payout ledger is manually operator-attested; it does not verify YouTube/AdSense payments.

A zero-dollar deployment is therefore possible, but free API availability and quotas are not guaranteed. When free capacity is exhausted, jobs should pause or retry later; they must not silently fall back to a paid provider. Local CPU time, storage, bandwidth, and electricity still have real costs.

## Animation quality and limits

The DEAD SERVER series uses reusable articulated 2D rigs, scene backgrounds, camera moves, faction effects, dialogue panels, and local FFmpeg rendering. This is actual character movement, not a slideshow. It is not hand-drawn, frame-by-frame studio anime: the current character art is procedural and vector-like. A later art pass should replace the procedural silhouettes with layered, hand-designed character sheets while preserving the existing rig/action interface.

The current free narration path uses one eSpeak voice. Dialogue appears in the scene, but separate character voice performances are not yet implemented. The free music path can create procedural instrumental tracks; it does not provide studio-quality AI singing. ACE-Step and other external-compute music providers stay disabled in free-only mode. Long-form tracks now get a separate text-led 16:9 YouTube cover image, which is registered as a rights-checked asset and uploaded with `thumbnails.set`; the actual music video still uses exactly one unmodified background image plus the moving waveform. The upload result records thumbnail success/failure separately. YouTube requires the channel to be eligible for custom thumbnails; a rejected thumbnail does not cause the already-uploaded video to be uploaded again.

## Analytics collection

The collector uses YouTube Reporting API jobs for `channel_basic_a3` (daily activity) and `channel_reach_basic_a1` (thumbnail impressions and CTR). Reports are daily CSVs and may arrive up to roughly 48 hours after the data day. It falls back to the YouTube Analytics API during initial job warm-up. It refreshes up to `ANALYTICS_DETAIL_VIDEO_LIMIT` videos per daily window (default 5) with separate per-video reports for:

- Audience retention curve, including relative-retention checkpoints at 10%, 25%, 50%, 75%, and 90% of video duration.
- Traffic-source type, including Shorts feed/search/suggested/browse where returned.
- Subscribed versus unsubscribed viewers.
- Country and device segments.
- Daily views, engaged views, average view duration, average view percentage, likes, comments, shares, watch time, and subscriber gains/losses.

The analytics poll defaults to twice daily. Detail reports are rate-limited per video and retried sooner after an error. A video with insufficient data may have no retention curve yet; the system records that absence instead of inventing a score.

### Metrics the API does not provide in this report

- Thumbnail impressions and thumbnail impression click-through rate are not available from the selected YouTube Analytics API report. The data model can store Studio-export values if a future importer is added, but automated thumbnail CTR optimization is not claimed.
- The Shorts Studio "chose to view" / "swiped away" measure is not directly returned by this report. `engagedViews / views` is stored as an **engaged-view ratio proxy**, not as the exact swipe-away metric.
- `relativeRetentionPerformance` is a comparison index against similar-length videos, not a percentage of viewers still watching. It must not be described as raw audience retention.

## How the feedback loop works

1. Analytics rows are persisted by channel, date, and video.
2. Per-video diagnostics store reach, watch time, retention curve, engagement rates, subscriber changes, discovery sources, and audience segments separately.
3. Strategy cohorts compare like with like: format, medium, series, hook type, title pattern, script angle, character, faction, ability, animation action, scene background, trope, story arc, theme, and duration bucket where those fields exist. Per-video reports expose the corresponding story/animation metadata alongside performance metrics.
4. Recommendations are shrunk toward neutral when evidence confidence is low. Cohorts below the configured sample/confidence threshold do not change planning.
5. Content planning uses confidence-qualified format/medium/series signals to adjust priority while preserving an exploration share.
6. Script, DEAD SERVER episode, and music prompts receive concise measured guidance (opening hook, midpoint pacing, ending payoff, and stronger-performing creative patterns). The system treats this as guidance, not a guarantee and not permission to invent facts.
7. The analytics job returns a per-video report with metric coverage and explicit diagnoses such as strong views/weak retention or strong retention/low views.

Do not optimize on a single metric. Compare videos within matching formats, lengths, series, and traffic-source mixes. Views measure reach; retention and average percentage viewed measure attention; shares/comments/likes and subscriber conversion measure different forms of response. Low sample sizes and missing Studio-only metrics must remain visible.

## Publication safety

Generated items remain private/review-required until a human clears rights, copyright status, Community Guidelines review, audience classification, and any required synthetic/altered-content disclosure. The publish gate requires a registered, rights-cleared video asset whose path matches the upload path. Upload privacy defaults to private. No automated system can guarantee Content ID clearance, monetization approval, or future YouTube distribution.

## Operational setup

1. Enable the YouTube Data API, YouTube Analytics API, and YouTube Reporting API in the Google Cloud project. Configure OAuth with YouTube upload and `yt-analytics.readonly` scopes. Reporting jobs create daily CSVs for channel activity and thumbnail reach; initial reports may take up to roughly 48 hours to arrive.
2. Configure at least one confirmed free text provider and its API key, or jobs will pause rather than use paid providers.
3. Leave `ANIMATED_SHORTS_ENABLED=0` until the series bible and first rendered episode have been reviewed.
4. Set `ANALYTICS_DETAIL_VIDEO_LIMIT` and `FREE_PROVIDER_DAILY_REQUEST_LIMIT` conservatively.
5. Keep SMTP credentials in deployment secrets; notifications remain disabled until explicitly configured.


## Notifications

Email notifications are opt-in. Set `EMAIL_NOTIFICATIONS_ENABLED=1`, configure SMTP secrets, and set the recipient in deployment secrets. The default event set includes service start, production-job start/completion, failures, stale-job recovery and safe configuration changes. Routine release polling and content-planning completions are intentionally excluded to prevent email flooding. Secrets such as API keys, OAuth tokens and SMTP passwords are never included in the configuration-change fingerprint.


## Analytics coverage and API limits

The detailed analytics collector uses YouTube's documented channel and playlist bulk report types: daily activity, thumbnail reach, traffic source, playback location, device/OS, demographics, sharing service, annotations, cards, end screens, subtitles, combined video dimensions, and playlist activity/traffic/playback/device/combined dimensions. Report IDs are versioned and must match Google's currently published report catalogue; the card report is `channel_cards_a1`, while the current end-screen report is `channel_end_screens_a2`. YouTube may omit low-volume demographic or other breakdowns for privacy. Audience retention curves are collected separately through the YouTube Analytics API's targeted retention query and are not available as a daily bulk-report dimension.

Detailed per-video report responses are paginated and include all known published uploads, even before their first analytics report arrives. They include recent daily metrics and compact per-facet dimension summaries. Bulk report files are daily snapshots, may be backfilled, and are not real-time. A report type is created only when the account exposes it; unavailable report types are recorded as per-type errors rather than blocking the other imports.


## Cohort scoring safeguards

Creative cohort recommendations use a normalized quality signal built from engaged-view ratio, average viewed percentage, thumbnail CTR where available, like/comment/share rates, and available relative-retention checkpoints. Raw view volume is deliberately excluded from this cohort score so a high-reach video does not automatically make its hook, character, trope or animation choice look intrinsically better. Reach and absolute views remain separate reporting dimensions. Compare Shorts against Shorts and long-form against long-form; do not interpret the composite index as a prediction of YouTube distribution. Missing retention data is treated as unavailable rather than a measured zero, while the confidence/sample thresholds still gate recommendations.


## CI runner incident (2026-12-12)

A minimal runner-smoke job was added alongside the Python 3.11/3.12/3.13 matrix. The smoke job and all matrix jobs currently terminate before their first step; GitHub exposes no step summaries or downloadable job logs. This means the current failure is upstream of checkout, dependency installation and pytest, and is not evidence of a failing application test. Repository Actions permissions, account billing/usage and GitHub-hosted runner availability must be checked before treating CI as green.
