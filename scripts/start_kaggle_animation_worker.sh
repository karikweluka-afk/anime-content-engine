#!/usr/bin/env bash
set -euo pipefail
: "${ACE_CONTROLLER_URL:?Set ACE_CONTROLLER_URL using Kaggle Secrets}"
: "${ACE_API_KEY:?Set ACE_API_KEY using Kaggle Secrets}"
# Dual T4: ACE-Step owns physical GPU 0; this isolated process owns GPU 1.
export ACE_ANIMATION_CUDA_DEVICE="${ACE_ANIMATION_CUDA_DEVICE:-1}"
export CUDA_VISIBLE_DEVICES="$ACE_ANIMATION_CUDA_DEVICE"
export COMPUTE_CLASSES=gpu
export ACE_ANIMATION_VIDEO_CODEC=h264_nvenc
export ACE_WORKER_NODE_ID="${ACE_WORKER_NODE_ID:-kaggle-animation-gpu1}"
export ACE_RENDER_WORK_DIR="${ACE_RENDER_WORK_DIR:-/kaggle/working/ace-render-worker}"
export ACE_WORKER_LEASE_SECONDS="${ACE_WORKER_LEASE_SECONDS:-1800}"
command -v nvidia-smi >/dev/null || { echo "NVIDIA runtime unavailable" >&2; exit 2; }
command -v ffmpeg >/dev/null || { echo "ffmpeg missing" >&2; exit 2; }
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q h264_nvenc || {
  echo "FFmpeg lacks h264_nvenc; refusing CPU fallback" >&2; exit 2;
}
ffmpeg -hide_banner -loglevel error -f lavfi -i color=c=black:s=64x64:r=1 -frames:v 1 -c:v h264_nvenc -f null - || {
  echo "NVENC hardware smoke test failed; refusing CPU fallback" >&2; exit 2;
}
python - <<'PY'
import os, torch
if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
    raise SystemExit("Expected exactly one visible CUDA device (physical GPU 1).")
print("Physical GPU selection:", os.environ["CUDA_VISIBLE_DEVICES"])
print("Logical CUDA device:", torch.cuda.get_device_name(0))
print("CUDA runtime:", torch.version.cuda)
print("NVENC: available")
PY
cd "$(dirname "$0")/.."
python scripts/render_worker.py
