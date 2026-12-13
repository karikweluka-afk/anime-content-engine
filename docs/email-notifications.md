# Operational email notifications

The worker can send operational email without adding a third-party Python dependency.
Notifications are sent through SMTP with certificate-verified TLS. SMTP transport errors
are logged and never cause a production job to fail or be retried.

## Configure after deployment

Set these values in the deployment environment or protected secret store; do not commit
credentials to Git:

- `EMAIL_NOTIFICATIONS_ENABLED=1`
- `EMAIL_SMTP_HOST` and `EMAIL_SMTP_PORT` (587 with STARTTLS, or 465 with implicit SSL)
- `EMAIL_SMTP_USERNAME` and `EMAIL_SMTP_PASSWORD` when the relay requires authentication
- `EMAIL_FROM` and `EMAIL_TO`

Choose one transport mode: `EMAIL_SMTP_SSL=1` for implicit TLS, or
`EMAIL_SMTP_STARTTLS=1` for STARTTLS. The default is STARTTLS on port 587.

## Events

`EMAIL_NOTIFICATION_EVENTS` is a comma-separated allowlist:

- `service_started`: worker starts after deployment/restart.
- `job_completed`: a pipeline stage finishes.
- `job_failed`: a stage fails or is queued for retry; the message includes its state.
- `job_recovered`: expired worker leases are recovered.
- `job_started`: optional, potentially high-volume per-job start updates.
- `config_changed`: a safe fingerprint detects changes to selected non-secret runtime settings and YAML configuration files; email reports changed setting/file names, never values or secrets.\n- `monetization_milestone_changed`: reports the current subscriber/watch-hour/Shorts-view progress and YPP/Shorts-module approval state when that snapshot changes. The first configured worker start sends a baseline; later updates are sent after the worker restarts with updated operator-attested YouTube Studio values. The message never includes the approval evidence reference itself.

Default events are service startup, completed jobs, failed jobs, recovered jobs and monetization milestone changes.
Add `job_started` only if start-of-stage messages are wanted; it can generate many emails.
No email address or SMTP credentials are assumed. Notifications remain disabled by default
until the deployment owner supplies and tests the recipient and SMTP credentials.

## Operational behavior

- SMTP sends run off the asyncio event loop.
- Notification failures are logged but do not interrupt rendering, uploads or queue processing.
- Email bodies include job IDs, stage names and error summaries; credentials are never included.
- This feature does not publish content or enable any paid provider.
