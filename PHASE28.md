# Phase 28 — Production hardening and publication governance

This phase fixes the remaining Phase 27 findings and adds a deterministic release gate.

## Fixes
- Root API version now matches the FastAPI application version (`0.6.0`).
- Explicit per-character instrumentation overrides are honored by `MusicDirector`; personality-derived values fill only missing fields.
- Character profile writes retry transient SQLite lock errors with bounded exponential backoff.
- Visualizer output filenames are path-safe and cannot escape the content directory.
- Music content IDs are sanitized into deterministic path-safe slugs.
- Music lyric generation carries the real content ID into provider/resource telemetry.
- Music planning creates the content row and `produce_music` job in one SQLite transaction.
- Music production no longer falsely advances to `scripted` merely because lyrics were generated; it remains planned until the full music asset pipeline succeeds.
- Failed publication claims can be reclaimed safely instead of remaining permanently stuck in `publishing`.

## New capability: publication governance
`app/publishing/gate.py` adds a deterministic pre-publication gate. It checks:
- content exists and is `ready_to_publish`;
- required script evidence is present for Shorts;
- linked assets are commercially cleared;
- the final video exists and is non-empty.

Unknown/non-commercial asset licensing blocks automatic publication rather than silently publishing it.

## Validation
- Full pytest suite: **99 passed**.
- Python compileall: passed.
- YAML parsing: passed.
- FastAPI `/health` and `/` smoke test: passed.
- 100 concurrent shared-pool requests with 41 total units: exactly **41 successes**, 59 rejected, provider remaining capacity reached 0, and 41 successful usage records were recorded.
