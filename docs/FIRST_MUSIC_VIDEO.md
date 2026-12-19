# First original music-video release

The first release is an original, instrumental SYSTEMA ULTIMUM track featuring
the Ashen Warden concept. It uses only the repository's no-quota procedural
music and artwork providers; it does not use copyrighted anime footage, samples,
named recording-artist imitation, paid APIs, or third-party model assets.

After the production PR is merged and the Oracle checkout is updated, run:

```bash
cd ~/anime-content-engine
.venv/bin/python scripts/create_first_music_video.py
```

The script sets `MUSIC_ENABLED=1` only for its own process, creates one
three-minute instrumental, generates one original 16:9 background image, adds
an audio-reactive waveform for the full track, validates the MP4, and runs the
publication evidence gate. It prints the exact video path and either
`ready_for_upload` or the specific gate errors. It does not upload.

Because the existing YouTube OAuth refresh token still lacks the channel-read
scope, use YouTube Studio for the first manual upload after the script reports
`ready_for_upload`. Keep the synthetic-media disclosure enabled. The release
is intentionally instrumental: the only currently approved no-cost local music
provider is instrumental-only; vocal providers remain disabled pending license,
cost and credential verification.
