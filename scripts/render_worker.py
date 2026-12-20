#!/usr/bin/env python3
"""Kaggle/remote worker for immutable, lease-bound short renders.

The controller creates render_short jobs. This process downloads only the
contract's named inputs, verifies every SHA-256, renders locally, uploads the
immutable MP4 while the lease is active, and returns its checksum.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.infrastructure.remote_worker import RemoteWorkerAgent
from app.production.qa import validate_artifact
from app.production.render import FFmpegRenderer
from app.production.animation_job import AnimationJobContract, verify_animation_inputs
from app.production.render_job import (
    RenderJobContract,
    sha256_file,
    verify_render_inputs,
)


def build_render_handler(agent: RemoteWorkerAgent):
    async def render_short(job: dict) -> dict:
        payload = job.get("payload") or {}
        contract = RenderJobContract.from_payload(payload.get("render_contract"))
        if payload.get("content_id") != contract.content_id:
            raise ValueError("Job content_id does not match the render contract")

        job_root = (agent.work_dir / contract.content_id / str(job["id"])).resolve()
        if agent.work_dir not in job_root.parents:
            raise ValueError("Render work directory escapes configured worker root")
        job_root.mkdir(parents=True, exist_ok=True)

        await agent.download_artifact(job, contract.audio_name, job_root / contract.audio_name)
        for name in contract.visual_names:
            await agent.download_artifact(job, name, job_root / name)
        if contract.subtitle_name:
            await agent.download_artifact(job, contract.subtitle_name, job_root / contract.subtitle_name)

        audio, visuals = verify_render_inputs(contract, job_root)
        subtitle_path = job_root / contract.subtitle_name if contract.subtitle_name else None
        if subtitle_path is not None and sha256_file(subtitle_path) != contract.subtitle_sha256:
            raise RuntimeError("Subtitle input checksum mismatch")
        output = job_root / contract.output_name
        durations = list(contract.visual_durations) or [contract.target_seconds / len(visuals)] * len(visuals)
        FFmpegRenderer().render(
            audio=audio,
            visuals=visuals,
            output=output,
            width=contract.width,
            height=contract.height,
            fps=contract.fps,
            visual_durations=durations,
            motion=contract.motion,
            subtitle_path=subtitle_path,
        )

        errors = validate_artifact(output, min_bytes=1024)
        if errors:
            raise RuntimeError("Render output failed artifact validation: " + ", ".join(errors))
        output_sha256 = sha256_file(output)
        upload = await agent.upload_artifact(job, contract.content_id, output)
        if int(upload.get("size", 0)) != output.stat().st_size:
            raise RuntimeError("Controller reported an unexpected uploaded artifact size")

        return {
            "artifact": contract.output_name,
            "output_sha256": output_sha256,
            "size_bytes": output.stat().st_size,
            "contract_schema_version": contract.schema_version,
        }

    return render_short


def build_animation_handler(agent: RemoteWorkerAgent):
    """Render the controller-staged procedural 2D scene manifest remotely."""
    async def render_animation(job: dict) -> dict:
        payload = job.get("payload") or {}
        contract = AnimationJobContract.from_payload(payload.get("animation_contract"))
        if payload.get("content_id") != contract.content_id:
            raise ValueError("Job content_id does not match the animation contract")

        job_root = (agent.work_dir / contract.content_id / str(job["id"])).resolve()
        if agent.work_dir not in job_root.parents:
            raise ValueError("Animation work directory escapes configured worker root")
        job_root.mkdir(parents=True, exist_ok=True)

        await agent.download_artifact(job, contract.audio_name, job_root / contract.audio_name)
        await agent.download_artifact(job, contract.scenes_name, job_root / contract.scenes_name)
        if contract.subtitle_name:
            await agent.download_artifact(job, contract.subtitle_name, job_root / contract.subtitle_name)

        audio, scenes_path, subtitle_path = verify_animation_inputs(contract, job_root)
        import json
        scenes = json.loads(scenes_path.read_text(encoding="utf-8"))
        if not isinstance(scenes, list) or not scenes:
            raise ValueError("Animation scene manifest must contain a non-empty array")

        output = job_root / contract.output_name
        from app.animation.gpu_2d import GPU2DRenderer
        mode = os.getenv("ACE_ANIMATION_ART_MODE", "procedural")
        options = dict(width=contract.width, height=contract.height, fps=contract.fps, max_scenes=12)
        if mode == "generated":
            from app.animation.generated_art import GeneratedArtRenderer
            renderer = GeneratedArtRenderer(
                model_path=os.environ["ACE_ANIMATION_ART_MODEL"],
                model_revision=os.environ["ACE_ANIMATION_ART_REVISION"],
                license_basis=os.environ["ACE_ANIMATION_ART_LICENSE_BASIS"],
                **options,
            )
        elif mode == "procedural":
            renderer = GPU2DRenderer(**options)
        else:
            raise ValueError(f"Unknown animation art mode: {mode}")
        renderer.render(
            scenes=scenes, audio=audio, output=output,
            target_seconds=contract.target_seconds, subtitle_path=subtitle_path,
        )
        errors = validate_artifact(output, min_bytes=1024)
        if errors:
            raise RuntimeError("Animation output failed artifact validation: " + ", ".join(errors))
        output_sha256 = sha256_file(output)
        upload = await agent.upload_artifact(job, contract.content_id, output)
        if int(upload.get("size", 0)) != output.stat().st_size:
            raise RuntimeError("Controller reported an unexpected uploaded animation size")
        return {
            "artifact": contract.output_name,
            "output_sha256": output_sha256,
            "size_bytes": output.stat().st_size,
            "contract_schema_version": contract.schema_version,
            "render_mode": "generated_art_2d" if mode == "generated" else "rigged_2d_cuda",
        }
    return render_animation


async def main() -> None:
    # This setting is process-local: it isolates the animation worker from
    # ACE-Step's separately launched GPU-0 process. On dual-T4 Kaggle, set
    # ACE_ANIMATION_CUDA_DEVICE=1 and ACE_ANIMATION_VIDEO_CODEC=h264_nvenc.
    animation_gpu = os.getenv("ACE_ANIMATION_CUDA_DEVICE", "1").strip()
    if not animation_gpu.isdigit():
        raise SystemExit("ACE_ANIMATION_CUDA_DEVICE must be a physical GPU index (1 on dual-T4 Kaggle).")
    os.environ["CUDA_VISIBLE_DEVICES"] = animation_gpu
    try:
        import torch
    except ImportError as exc:
        raise SystemExit("GPU worker requires CUDA-enabled PyTorch.") from exc
    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise SystemExit("GPU worker refused to start: selected CUDA GPU unavailable.")
    if os.getenv("ACE_ANIMATION_VIDEO_CODEC", "h264_nvenc").lower() != "h264_nvenc":
        raise SystemExit("GPU worker requires h264_nvenc; CPU fallback is disabled.")
    nvenc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=64x64:r=1", "-frames:v", "1",
         "-c:v", "h264_nvenc", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    if nvenc.returncode:
        raise SystemExit("GPU worker refused to start: NVENC smoke test failed: " + nvenc.stderr[-1000:])
    print("Animation CUDA device:", torch.cuda.get_device_name(0))
    print("Animation NVENC smoke test: passed")
    controller_url = os.environ["ACE_CONTROLLER_URL"]
    api_key = os.environ["ACE_API_KEY"]
    classes = tuple(
        item.strip()
        for item in os.getenv("COMPUTE_CLASSES", "gpu").split(",")
        if item.strip()
    )
    if "gpu" not in classes:
        raise SystemExit("This animation worker must register the gpu compute class.")
    agent = RemoteWorkerAgent(
        controller_url,
        api_key,
        node_id=os.getenv("ACE_WORKER_NODE_ID"),
        compute_classes=classes,
        lease_seconds=int(os.getenv("ACE_WORKER_LEASE_SECONDS", "1800")),
        poll_seconds=float(os.getenv("ACE_WORKER_POLL_SECONDS", "2")),
        work_dir=os.getenv("ACE_RENDER_WORK_DIR", "data/render-worker"),
    )
    agent.handlers["render_short"] = build_render_handler(agent)
    agent.handlers["render_animation"] = build_animation_handler(agent)
    await agent.run()


if __name__ == "__main__":
    asyncio.run(main())

