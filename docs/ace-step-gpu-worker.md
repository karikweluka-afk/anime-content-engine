# ACE-Step 1.5 GPU worker

## Architecture

Run ACE-Step on a separate GPU-capable machine. Keep the Anime Content Engine
controller, SQLite database, scheduler, provider registry and queue on the
existing controller host. The controller submits one generation task to the
ACE-Step HTTP API, polls its task ID, downloads the finished audio, and then
continues through the existing audio QA, artwork, single-image waveform video,
review and YouTube workflows.

Do not install the model weights on the 1 GB Oracle controller. Do not expose
the ACE-Step API directly to the public internet. Put it on a private network
or behind an authenticated HTTPS tunnel/reverse proxy, and allow inbound
requests only from the controller.

## Controller configuration

The provider remains deliberately disabled and marked `requires_review` in
`config/providers.yaml`. This is intentional: enabling an API endpoint is not
the same as clearing the model weights and account terms for commercial use.

After a GPU worker is running and the applicable model-weight and provider
terms have been reviewed, configure the controller's private environment:

```dotenv
ACESTEP_BASE_URL=https://<private-gpu-worker-host>
ACESTEP_API_KEY=<same-secret-configured-on-the-ACE-Step-server>
```

Do not commit these values or paste the API key into an issue or chat. The
server-side ACE-Step API supports bearer-token authentication when an API key
is configured. Use TLS when traffic crosses an untrusted network.

The provider configuration supports these settings:

| Setting | Default | Purpose |
|---|---|---|
| `base_url` | `http://127.0.0.1:8001` | API server; `ACESTEP_BASE_URL` overrides it |
| `model` | `acestep-v15-turbo` | DiT model selected on the GPU worker |
| `thinking` | `false` | Enable 5Hz LM-enhanced audio-code generation |
| `use_format` | `false` | Let the ACE-Step LM enhance caption and lyrics |
| `vocal_language` | `en` | Language of supplied lyrics |
| `request_timeout_seconds` | `120` | HTTP request timeout for each API call |

The generation call uses the official asynchronous API sequence:

1. `POST /release_task` with the prompt, lyrics, duration, model and generation
   settings.
2. `POST /query_result` with `task_id_list` until the task succeeds or fails.
3. `GET /v1/audio?path=...` using the audio URL returned by the task.

The adapter validates duration, restricts downloads to the configured API host,
writes audio atomically, and records the task/model metadata. It does not
re-submit a task after the GPU has accepted it if polling times out or fails;
this avoids silently creating duplicate GPU generations. Such cases require
inspection before retrying.

## GPU worker deployment checklist

1. Select a GPU with enough VRAM for the chosen DiT model and optional 5Hz LM.
   A 16 GB card is a sensible initial target; 24 GB provides more headroom.
   Actual capacity depends on model selection, LM use, offload settings, batch
   size and requested duration.
2. Install the exact ACE-Step 1.5 release and its documented model weights on
   the GPU host. Pin the release/commit used for production.
3. Start the native API server on a private interface, with API-key
   authentication enabled. Keep its output directory persistent for the
   lifetime of each task.
4. Confirm the controller can reach `/health`, `/v1/models`, and the
   authenticated generation endpoints over the private connection.
5. Configure `ACESTEP_BASE_URL` and `ACESTEP_API_KEY` on the controller.
6. Run the adapter contract tests and a single real generation. Verify that
   the downloaded MP3 opens, has non-zero duration, contains the expected
   vocal/instrumental result, and survives controller restart.
7. Only then consider changing `enabled: false` and `license_status:
   requires_review`. Do not make those changes until the model-weight license,
   API provider terms, and intended monetized use have been reviewed.

## Operational constraints

- The ACE-Step API's task queue is separate from the controller's job queue.
  Keep generation concurrency low initially (one task at a time).
- A controller timeout does not prove the remote task stopped. Check the
  ACE-Step task/server status before manually retrying a timed-out generation.
- Keep generated audio on persistent storage until the controller confirms
  download and validation.
- Do not assume two GPU cards combine their VRAM into one larger device.
- The existing procedural instrumental provider remains the no-quota fallback.
  It does not sing lyrics and should not be described as an ACE-Step substitute.
- Human review and third-party character/franchise rights checks remain
  mandatory. A music model's commercial license does not grant rights to anime
  characters, franchise names, dialogue, artwork or plot expression.

## Validation status

`tests/test_ace_step.py` exercises request construction, task polling, success
and failure responses, download handling, timeout behaviour, duration bounds,
and rejection of audio URLs pointing to a different host. These are mocked
contract tests; a live GPU integration test is still required before enabling
the provider for production.
