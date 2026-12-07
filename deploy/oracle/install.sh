#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/home/ubuntu/anime-content-engine}"
APP_USER="${APP_USER:-ubuntu}"

if [[ ! -d "$APP_DIR/.git" ]]; then
  echo "Repository not found at $APP_DIR" >&2
  exit 1
fi

cd "$APP_DIR"

if [[ ! -f .env.example ]]; then
  echo "Missing .env.example in $APP_DIR" >&2
  exit 1
fi

if [[ "$(id -un)" != "$APP_USER" ]]; then
  echo "Run as $APP_USER; do not invoke this script through sudo." >&2
  exit 1
fi

if [[ ! -f .env ]]; then
  cp .env.example .env
  chmod 600 .env
  echo "Created .env from .env.example. Set ACE_API_KEY and provider/YouTube credentials, then rerun this installer." >&2
  exit 1
fi

chmod 600 .env

API_KEY="$(sed -n 's/^ACE_API_KEY=//p' .env | tail -n 1)"
if [[ -z "$API_KEY" || "$API_KEY" == "replace-with-a-long-random-secret" || ${#API_KEY} -lt 32 ]]; then
  echo "Set ACE_API_KEY to a unique random secret of at least 32 characters in $APP_DIR/.env." >&2
  echo "Generate one with: openssl rand -hex 32" >&2
  exit 1
fi

sudo apt-get update
sudo apt-get install -y python3-venv python3-pip ffmpeg espeak-ng git
PYTHON_BIN="$(command -v python3.12 || command -v python3.11 || command -v python3)"
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 or newer is required. Install python3.11 or python3.12 and rerun this installer." >&2
  exit 1
fi
case "$(basename "$PYTHON_BIN")" in
  python3.11) sudo apt-get install -y python3.11-venv ;;
  python3.12) sudo apt-get install -y python3.12-venv ;;
esac
"$PYTHON_BIN" -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python scripts/validate_config.py
python scripts/init_db.py

sudo chown -R "$APP_USER:$APP_USER" "$APP_DIR"

sudo tee /etc/systemd/system/anime-engine-api.service >/dev/null <<EOF
[Unit]
Description=Anime Content Engine API
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080
Restart=always
RestartSec=5
TimeoutStopSec=30
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/anime-engine-worker.service >/dev/null <<EOF
[Unit]
Description=Anime Content Engine Autonomous Worker
After=network-online.target anime-engine-api.service
Wants=network-online.target
Requires=anime-engine-api.service

[Service]
Type=simple
User=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/python scripts/worker.py
Restart=always
RestartSec=10
TimeoutStopSec=60
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now anime-engine-api.service anime-engine-worker.service

echo "Installed. API is bound to 127.0.0.1:8080; use an SSH tunnel for remote administration."
echo "Check: sudo systemctl status anime-engine-api anime-engine-worker"
