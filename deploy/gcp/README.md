# GCP controller deployment

The intended Always Free controller candidate is a Compute Engine `e2-micro`. Google currently lists one e2-micro VM per month in its Free Tier for eligible customers. Verify eligibility in the target billing account before creating it.

This VM is **controller/state only**. Do not schedule heavy FFmpeg/music generation on it. Heavy work is assigned to registered burst workers.

## Required instance metadata

- `REPO_URL`: URL of this repository

## Required `/opt/anime-content-engine/.env`

Set secrets outside source control:

- `ACE_API_KEY`
- provider API keys actually approved for use
- YouTube OAuth secret/token if publishing is enabled
- optional `WATCHDOG_TOKEN`

Then use `startup.sh` as the VM startup script.

Do not expose port 8080 directly to the internet without a firewall/reverse-proxy policy. The health endpoint can be public if desired; worker/job endpoints require `ACE_API_KEY`.
