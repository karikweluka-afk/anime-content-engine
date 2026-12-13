#!/usr/bin/env bash
set -euo pipefail

MODEL="${OLLAMA_MODEL:-qwen2.5:1.5b}"

if [[ -r /proc/meminfo ]]; then
  total_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
  if [[ "${total_kb:-0}" -lt 4000000 && "${OLLAMA_ALLOW_LOW_RAM:-0}" != "1" ]]; then
    echo "At least 4 GB RAM is recommended for Qwen2.5 1.5B. Set OLLAMA_ALLOW_LOW_RAM=1 to override." >&2
    exit 1
  fi
fi

if command -v df >/dev/null 2>&1; then
  free_kb="$(df -Pk . | awk 'NR==2 {print $4}')"
  if [[ "${free_kb:-0}" -lt 3000000 ]]; then
    echo "At least 3 GB free disk space is required for Ollama and the model." >&2
    exit 1
  fi
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required to install Ollama." >&2
  exit 1
fi

if ! command -v ollama >/dev/null 2>&1; then
  echo "Installing Ollama (local CPU inference; no paid API is used)..."
  curl -fsSL https://ollama.com/install.sh | sh
fi

if command -v systemctl >/dev/null 2>&1; then
  if command -v sudo >/dev/null 2>&1; then
    sudo systemctl enable --now ollama
  else
    systemctl enable --now ollama
  fi
fi

echo "Pulling ${MODEL}; this download requires roughly 1-2 GB of disk space..."
ollama pull "${MODEL}"

echo "Checking the local inference endpoint..."
curl -fsS http://127.0.0.1:11434/api/tags >/dev/null

cat <<'EOF'
Ollama is ready.
Set these values in the deployment environment, then restart the worker:
  OLLAMA_ENABLED=1
  OLLAMA_API_KEY=ollama-local

The configured default is Qwen2.5 1.5B Instruct (Apache-2.0).
CPU generation is slower and less capable than the larger free hosted models.
EOF
