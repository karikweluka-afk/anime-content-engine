# Distributed rendering workers

## Control plane

Oracle runs the API, SQLite-backed queue, workflow coordinator, publication gate,
and artifact finalizer. It does not render videos or run model inference.

Workers connect outbound to the controller over HTTPS, register their compute
classes, claim a lease, heartbeat while working, and transfer only artifacts
named by the immutable job contract. Each transfer and acknowledgement is bound
to the worker node and current lease token. Render outputs are immutable and
are checked again by the controller before a manifest or video asset is updated.

## Worker job classes

- `render_short`: FFmpeg rendering from staged audio, still images, and subtitles.
- `render_animation`: procedural articulated 2D character animation from a
  staged, normalized scene manifest, audio, and optional subtitles.
- Both render job types are `heavy`. Oracle's local worker claims `light` workflow jobs and `music` orchestration jobs only; the music handler calls the separately hosted ACE-Step service and does not run GPU inference on Oracle. It never claims `heavy` or `gpu` render jobs.

## Dual-T4 Kaggle layout

Run ACE-Step as its own process with physical GPU 0 visible to that process.
Run the rendering worker as a separate process with physical GPU 1 visible only
to that process. For the animation worker process:

```bash
export ACE_CONTROLLER_URL="https://YOUR_CONTROLLER_HOST"
export ACE_API_KEY="YOUR_WORKER_API_KEY"
export COMPUTE_CLASSES="heavy"
export ACE_ANIMATION_CUDA_DEVICE="1"
export ACE_ANIMATION_VIDEO_CODEC="h264_nvenc"
python scripts/render_worker.py
```

The environment variable `CUDA_VISIBLE_DEVICES` is set inside the worker
process before it starts claiming jobs. It does not change the already-running
ACE-Step process. FFmpeg uses NVENC for H.264 encoding when the installed FFmpeg
build exposes `h264_nvenc`; otherwise the renderer falls back to the free
`libx264` CPU encoder.

**Important limitation:** the current 2D puppet renderer draws frames with
Pillow on CPU. GPU 1 accelerates video encoding through NVENC when available;
it does not accelerate the Python/Pillow character-rig rasterization. This
architecture therefore moves animation work off Oracle, but does not claim
GPU-accelerated frame synthesis. A future GPU-native renderer would require a
separate implementation and performance validation.

## Durability and failure behavior

Kaggle worker storage is temporary. Inputs are downloaded from controller-owned
staging storage, and completed MP4s are uploaded to controller storage before a
job can complete. Workers do not access the controller database. If a lease is
lost, the worker cancels the render and does not acknowledge completion. The
controller retries expired leases. A successful upload is immutable; retries
must use a new job lease and cannot overwrite an earlier artifact.

The finalizer verifies the output checksum, byte size, FFprobe duration, and
automated media QA before it registers the video asset. Publication remains
blocked unless the independent automated rights, copyright, policy, audience,
safety, and synthetic-media evidence checks all pass. No human approval route
or reviewer queue is part of the API.

## Automated publication evidence

Before admission, the controller runs deterministic local evidence production:

- Text-risk rules populate policy and safety results. A flagged item is held.
- Original-work status is accepted only when the content is marked original and
  every linked production asset has verified commercial rights with no uncleared
  third-party use.
- Third-party material without per-use rights evidence remains held.
- Synthetic-media uploads set YouTube's `containsSyntheticMedia` declaration.
- Audience classification must be explicit. Set
  `YOUTUBE_AUDIENCE_CLASSIFICATION=made_for_kids` or
  `YOUTUBE_AUDIENCE_CLASSIFICATION=not_made_for_kids` after determining the
  channel's intended audience; there is no guessed default.

The local text-risk rules are a conservative pre-upload screen, not a guarantee
of YouTube Community Guidelines compliance. The public YouTube Data API does
not provide a pre-publication Content ID clearance result. Content relying on
third-party copyrighted source material therefore remains held until valid
rights evidence is recorded; the pipeline does not invent a clearance result.
