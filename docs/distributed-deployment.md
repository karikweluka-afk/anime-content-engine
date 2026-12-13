# Distributed deployment model

Phase 31 makes compute a pool rather than a single VM. The controller owns durable job state; workers lease jobs over authenticated HTTP. A lease token prevents a stale or foreign worker from completing another worker's job.

## Roles

- **Controller:** scheduler, SQLite state, provider/resource accounting, publication state.
- **Persistent workers:** long-lived CPU workers for light/heavy tasks.
- **Burst workers:** ephemeral workers used when free compute is available.
- **Hosted AI providers:** text, image, TTS or music inference performed by the provider; their capacity is additive within each interchangeable resource pool.
- **Cloudflare watchdog:** health/recovery checks; no heavy computation.

## Worker classes

`light`, `heavy`, `music`, `gpu`.

A job declares one class. A worker claims only compatible jobs. This prevents multiple heavy FFmpeg jobs from accidentally landing on a small controller VM.

## Controller API

All worker endpoints require `X-API-Key: $ACE_API_KEY`.

- `POST /workers/register`
- `POST /workers/heartbeat`
- `POST /workers/claim`
- `POST /workers/heartbeat-job`
- `POST /workers/complete`
- `POST /workers/fail`
- `POST /workers/artifact`
- `GET /workers`

Remote jobs receive a lease token. Completion/heartbeat/failure must include the same token and worker ID, and expired leases are rejected. The artifact endpoint also requires the active `job_id`, `lease_token`, and matching `content_id`; an authenticated worker cannot upload into an arbitrary content folder. Uploads are bounded by `ACE_MAX_ARTIFACT_BYTES` (default 512 MiB, hard maximum 2 GiB) and are atomically renamed after a complete transfer.

## Remote worker

The generic client is `app.infrastructure.remote_worker.RemoteWorkerAgent` and the launcher is `scripts/remote_worker.py`. Remote controller URLs must use HTTPS; plain HTTP is accepted only for loopback development addresses.

Set:

```text
ACE_CONTROLLER_URL=https://controller.example
ACE_API_KEY=<secret>
COMPUTE_CLASSES=heavy
ACE_REMOTE_HANDLER_MODULE=my_worker_handlers
```

The handler module must expose `register(agent)` and explicitly register trusted Python handlers. The launcher does **not** execute arbitrary shell commands.

### Important state rule

A remote worker does not magically gain access to controller-local SQLite files. For jobs that read/write persistent application state, use a shared database/object store or make the job self-contained. The artifact endpoint exists so completed media can be transferred to the controller; the production deployment should eventually replace the local artifact inbox with object storage.

## Free-compute policy

Do not count promotional credits as permanent capacity. Each node records whether it is persistent/burst and its compute classes. The scheduler should count only healthy, currently reachable nodes. Oracle Always Free, Google free resources and ephemeral CI/serverless resources can therefore coexist without pretending that all capacity is permanently available.

## Safety

- No fake accounts or quota circumvention.
- Do not enable paid cloud resources unless an explicit budget is configured.
- Do not put API keys in source control.
- Commercial publishing requires the existing license gate.
