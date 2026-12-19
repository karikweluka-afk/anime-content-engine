# Dedicated GPU animation worker

Oracle is the control plane only. Character-animation jobs are enqueued as
`compute_class=gpu`; the Oracle worker's normal `light,music` classes cannot
claim them. The remote worker uses a CUDA tensor rasterizer for every animated
frame and NVIDIA NVENC for encoding. It has no Pillow/libx264 fallback.

## Dual-T4 Kaggle allocation

Reserve physical GPU 0 for ACE-Step and physical GPU 1 for animation. Run the
animation worker as a separate process with `CUDA_VISIBLE_DEVICES=1`. PyTorch
then exposes the selected physical GPU as logical `cuda:0` inside that
process. Do not start ACE-Step with the animation worker's visibility mask.

1. Enable a Kaggle GPU accelerator with two T4 devices.
2. Clone this repository in the Kaggle notebook and install the project
   requirements. Use Kaggle's preinstalled CUDA-enabled PyTorch.
3. Store `ACE_CONTROLLER_URL` and `ACE_API_KEY` in Kaggle Secrets and expose
   them as environment variables. Never commit credentials.
4. Confirm the session's FFmpeg build has `h264_nvenc`.
5. Run `bash scripts/start_kaggle_animation_worker.sh`.

The startup script verifies one visible CUDA device and NVENC before registering
node `kaggle-animation-gpu1` with compute class `gpu`.

## Fail-closed guarantees

- Missing CUDA/PyTorch, unavailable GPU, or missing NVENC stops startup.
- Animation queue jobs use `gpu`; the remote worker registers only `gpu`.
- All per-frame geometry, fills, effects and compositing are rasterized in CUDA
  tensors; finished frames are transferred to FFmpeg for NVENC encoding.
- GPU render errors follow the normal job retry/lease policy. There is no silent
  CPU rendering or encoding fallback.
- Kaggle sessions are temporary. Restart this worker after a session restart;
  Oracle's API and control-plane worker remain online.
