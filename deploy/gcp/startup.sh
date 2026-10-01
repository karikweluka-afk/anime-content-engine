#!/bin/bash
set -euo pipefail
APP_DIR=/opt/anime-content-engine
REPO_URL="${REPO_URL:?Set REPO_URL in instance metadata}"
mkdir -p "$APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone "$REPO_URL" "$APP_DIR"
else
  git -C "$APP_DIR" pull --ff-only
fi
cd "$APP_DIR"
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
mkdir -p data/database data/secrets data/worker_artifacts
python scripts/init_db.py
cat >/etc/systemd/system/anime-engine.service <<EOF
[Unit]
Description=Anime Content Engine controller
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now anime-engine.service
