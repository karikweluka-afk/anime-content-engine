# Oracle Cloud deployment

This directory contains the systemd installer for the controller/API and autonomous worker. It does not provision an Oracle instance, create credentials, or expose the API publicly.

## Safety model

- Keep the API bound to `127.0.0.1:8080`; administer it through an SSH tunnel.
- Keep `.env` and `data/secrets/youtube_token.json` on the server only. The installer enforces mode 0600 on `.env`.
- Keep `ALLOW_PAID_PROVIDERS=0` and `MUSIC_ENABLED=0` until provider terms, quota, and budget are reviewed.
- Do not run `scripts/provider_probe.py --live` during routine installation: live probes consume provider quota and may create billable requests.
- The worker and API share the same SQLite database on one host. Remote workers do not share this local database; remote artifact storage needs a separate shared-storage design.

## Before installation

After Python dependencies are installed in the project virtual environment, run these checks from the repository root:

```bash
. .venv/bin/activate
python scripts/validate_config.py
python scripts/preflight.py
python -m compileall -q app scripts tests
pytest -q
```

The host needs Python 3.11 or newer, FFmpeg, ffprobe, eSpeak NG, and at least 2 GiB RAM / 10 GiB free disk for the default preflight thresholds. Ubuntu 20.04's stock Python 3.8 and Ubuntu 22.04's stock Python 3.10 are below the supported version; use a supported Python install or a current Ubuntu image (24.04 includes Python 3.12). The installer deliberately refuses older runtimes. The controller may run on a smaller VM, but do not assume that such a host can render videos reliably.

## Install

1. Clone the reviewed branch/commit and inspect it before installation.
2. Copy `.env.example` to `.env`, set `ACE_API_KEY` to a unique random value of at least 32 characters (generate one with `openssl rand -hex 32`), and leave optional provider credentials empty until authorized.
3. Set permissions with `chmod 600 .env`.
4. Run as the application user: `APP_DIR="$PWD" APP_USER="$USER" bash deploy/oracle/install.sh` (the script uses sudo for system packages and systemd).

The installer creates a virtual environment, installs dependencies, initializes SQLite, installs API and worker systemd units, and enables them. It refuses to proceed without a non-placeholder API key and Python 3.11+.

## Verify

```bash
sudo systemctl --no-pager --full status anime-engine-api anime-engine-worker
curl --fail http://127.0.0.1:8080/health
python scripts/provider_probe.py
```

The non-live provider probe reports which adapters have credentials. Do not expose port 8080 to the public internet; use an SSH tunnel:

```powershell
ssh -L 8080:127.0.0.1:8080 ubuntu@YOUR_ORACLE_PUBLIC_IP
```

Then browse to `http://127.0.0.1:8080/docs` locally. If your SSH key is not loaded in the agent or a default SSH location, add `-i /path/to/private-key`; never paste the private key into chat.

## Update and rollback

The installer deliberately does not fetch, reset, or switch Git branches. Review and deploy a specific commit explicitly:

```bash
git status --short --branch
git fetch origin
git checkout --detach YOUR_REVIEWED_COMMIT
APP_DIR="$PWD" APP_USER="$USER" bash deploy/oracle/install.sh
```

Before changing commits, back up `data/database/engine.db` and `.env`. For rollback, stop both services, restore the previous reviewed commit, restore the database backup if the schema changed, rerun the installer, and start the services. Do not run a destructive `git reset --hard` on a host with uncommitted data.

## OAuth

Run `scripts/youtube_auth.py` on a trusted local computer with a Google Desktop OAuth client ID and secret. Grant the requested YouTube and Analytics scopes. Transfer only the refresh token into the server's secret environment; do not commit or share the token file. OAuth consent and Google Cloud API enablement remain owner actions.
