# DEAD SERVER — Rigged 2D animation pipeline

## Production choice

The first production format is reusable 2D cutout/puppet animation, not per-shot generated images and not 3D.

Why:
- The recurring cast (Ruin, the Radiant Champion, Saint Aurelia, the Princess, Morrow and Vex) can be reused across episodes.
- Character rigs can change pose and action without paying for a new image on every shot.
- Local rendering uses Pillow and FFmpeg; no GPU or hosted image-generation endpoint is required.
- 2D art direction keeps the channel's strong white/gold versus black/violet/green faction contrast legible.
- 3D would add model creation, UVs/materials, skeleton rigging, lighting, render setup and higher cloud compute. It becomes attractive later if the series needs extensive camera travel, complex physical interaction or long-form cinematic episodes.

## What is animated

`app/animation/rigged_2d.py` renders each frame from reusable faction-specific character rigs. The current rig set supports:
- Ruin/Morrow/Vex: skeletal undead with corroded black armour, violet trim and cold-blue soul fire.
- Holy knights/Radiant Champion/Grand Inquisitor: polished white/silver armour with gold trim and radiant weapon effects.
- Saint Aurelia/holy maidens: ivory-and-white robes, gold trim, halo and staff.
- Princess: royal silhouette, crown and active movement poses.

Actions: idle, talk, walk, run, attack, cast, hit, victory, point and fall. Scene backgrounds: castle, cathedral, dungeon, treasury, battlefield, crypt and village. Holy and necromantic effects are animated separately. Dialogue is displayed in scene speech panels; narration and timed subtitles remain the audio spine.

The renderer is deterministic and local. A 55-second episode is encoded at 720x1280/24fps by default. The dimensions/fps can be lowered in tests or raised on a sufficiently capable host.

## Episode contract

The script generator must return 3–7 scenes. Each scene includes:
- visual_prompt, action and dialogue
- animation.background
- animation.characters[] with exact recurring character name, supported action and position
- optional faction effects and duration

The first scene must stage Ruin against at least one Holy Order character. Across the episode, characters must perform active actions; an all-idle scene list is rejected. The creative gate also checks the classic fantasy trope, faction abilities, satire, villainous loot motivation, dark tone, continuity and narration length.

## Cost and provider safeguards

- No per-shot image-generation requests are made in rigged_2d mode.
- Local TTS (eSpeak) and local animation are the lowest-cost default.
- Remote free LLM providers are blocked unless their provider-specific confirmation variable is set to `1`.
- Remote free-tier calls have an app-level UTC daily request cap (`FREE_PROVIDER_DAILY_REQUEST_LIMIT`, default 3 per provider/day) because upstream free quotas may be opaque or change.
- Explicit `ProviderError(consumed=False)` is the only failure that refunds a remote free-tier reservation. Unknown timeouts retain quota because the request may have been accepted.
- Paid providers are never accepted by `FreeOnlyRouter`, even if the general provider configuration allows paid providers elsewhere.
- Animated Shorts remain opt-in with `ANIMATED_SHORTS_ENABLED=0` by default.
- The payout ledger requires explicit operator attestation plus an evidence reference. It does not independently verify YouTube/AdSense payment records. It is not connected to provider billing; paid generation remains disabled.

## Continuity and safety

A SQLite lease prevents two workers from generating the same episode number concurrently. Deterministic episode IDs make retries idempotent; a completed episode repairs the story counter after a worker crash, and an already-published episode is never overwritten. Story continuity advances only after a rendered and QA-passing episode. The animation scene plan is saved alongside the output for reproducibility. Outputs remain `review_required`; there is no auto-publish action in this pipeline.

## Run locally

1. Install the repository requirements and ensure FFmpeg/ffprobe are installed.
2. Configure a commercially permitted free text provider and set its provider-specific free-tier confirmation variable (for example `GROQ_FREE_TIER_CONFIRMED=1` or `OPENROUTER_FREE_TIER_CONFIRMED=1`).
3. Keep `ANIMATED_SHORTS_ENABLED=0` until the story bible, output and review process are approved.
4. To render a single test episode, enable the flag in a local environment only and run:

```bash
python scripts/animated_shorts.py --run
```

5. Inspect the MP4, the `animation-scenes.json` manifest, captions, rights metadata and QA state. It must remain in human review until cleared.

## Known limitations

This is an automated stylised 2D puppet-animation system, not hand-drawn frame-by-frame anime. Its first rig set is procedural vector-like art, so it needs a dedicated art pass (custom character turnarounds, refined layered parts, expression sheets, mouth shapes, props and background packs) before it can match premium anime production quality. The renderer supplies real articulated movement and action rather than still-image pans, but character dialogue currently uses one narration track with visual speech panels, not a separately cast voice per character.
