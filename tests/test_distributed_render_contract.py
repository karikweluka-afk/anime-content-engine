from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.production.render_job import (
    RenderJobContract,
    stage_render_inputs,
    verify_render_inputs,
)


def test_render_contract_rejects_path_traversal():
    payload = {
        "schema_version": 1,
        "content_id": "episode-1",
        "audio_name": "../audio.wav",
        "visual_names": ["visual-00.png"],
        "output_name": "final.mp4",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "target_seconds": 50,
        "audio_sha256": "a" * 64,
        "visual_sha256": ["b" * 64],
        "subtitle_name": None,
        "subtitle_sha256": None,
        "visual_durations": [],
        "motion": True,
    }
    with pytest.raises(ValueError, match="filename"):
        RenderJobContract.from_payload(payload)


def test_render_contract_rejects_unexpected_fields():
    payload = {
        "schema_version": 1,
        "content_id": "episode-1",
        "audio_name": "audio.wav",
        "visual_names": ["visual-00.png"],
        "output_name": "final.mp4",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "target_seconds": 50,
        "audio_sha256": "a" * 64,
        "visual_sha256": ["b" * 64],
        "controller_path": "/etc/passwd",
    }
    with pytest.raises(ValueError, match="unexpected"):
        RenderJobContract.from_payload(payload)


def test_stage_uses_unique_stable_names_and_verifies_hashes(tmp_path: Path):
    audio = tmp_path / "same.wav"
    first = tmp_path / "same.png"
    second = tmp_path / "same.jpg"
    audio.write_bytes(b"audio-bytes")
    first.write_bytes(b"first-visual")
    second.write_bytes(b"second-visual")

    contract, inputs = stage_render_inputs(
        "episode-1", audio, [first, second], root=tmp_path / "inbox",
        target_seconds=42,
    )
    assert contract.audio_name.startswith("audio-") and contract.audio_name.endswith(".wav")
    assert contract.visual_names[0].startswith("visual-00-") and contract.visual_names[0].endswith(".png")
    assert contract.visual_names[1].startswith("visual-01-") and contract.visual_names[1].endswith(".jpg")
    assert len(set(contract.visual_names)) == 2
    staged_audio, staged_visuals = verify_render_inputs(contract, inputs)
    assert staged_audio.read_bytes() == b"audio-bytes"
    assert [p.read_bytes() for p in staged_visuals] == [b"first-visual", b"second-visual"]
    assert contract.audio_sha256 == hashlib.sha256(b"audio-bytes").hexdigest()


def test_tampered_staged_input_is_rejected(tmp_path: Path):
    audio = tmp_path / "audio.wav"
    visual = tmp_path / "visual.png"
    audio.write_bytes(b"audio")
    visual.write_bytes(b"visual")
    contract, inputs = stage_render_inputs("episode-2", audio, [visual], root=tmp_path / "inbox")
    (inputs / contract.visual_names[0]).write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="checksum"):
        verify_render_inputs(contract, inputs)


def test_animation_contract_stages_scene_manifest_and_verifies_checksums(tmp_path: Path):
    from app.production.animation_job import (
        AnimationJobContract, stage_animation_render_inputs, verify_animation_inputs,
    )
    audio = tmp_path / "voice.wav"
    audio.write_bytes(b"animation-audio")
    scenes = [{
        "action": "Ruin attacks the champion",
        "dialogue": "Your sacred invoice is overdue.",
        "animation": {
            "background": "cathedral",
            "characters": [
                {"name": "Ruin", "action": "attack", "position": "left"},
                {"name": "Radiant Champion", "action": "hit", "position": "right"},
            ],
            "effects": ["necromancy", "holy"],
            "duration_seconds": 6,
        },
    }]
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\\n00:00:00,000 --> 00:00:02,000\\nThe siege begins.\\n", encoding="utf-8")
    contract, inputs = stage_animation_render_inputs(
        "episode-animation", audio, scenes, root=tmp_path / "inbox",
        target_seconds=6, width=640, height=360, fps=6, subtitle_path=subtitles,
    )
    restored = AnimationJobContract.from_payload(contract.to_payload())
    staged_audio, staged_scenes, staged_subtitles = verify_animation_inputs(restored, inputs)
    assert staged_audio.read_bytes() == audio.read_bytes()
    assert staged_scenes.is_file() and staged_subtitles.is_file()
    staged_scene_data = json.loads(staged_scenes.read_text(encoding="utf-8"))
    assert staged_scene_data[0]["animation"]["characters"][0]["name"] == "Ruin"
    assert restored.content_id == "episode-animation"
    assert restored.output_name == "final.mp4"


def test_animation_contract_rejects_scene_manifest_path_traversal():
    from app.production.animation_job import AnimationJobContract
    payload = {
        "schema_version": 1, "content_id": "episode-animation",
        "audio_name": "audio.wav", "scenes_name": "../scenes.json",
        "output_name": "final.mp4", "width": 720, "height": 1280,
        "fps": 24, "target_seconds": 50,
        "audio_sha256": "a" * 64, "scenes_sha256": "b" * 64,
        "subtitle_name": None, "subtitle_sha256": None,
    }
    with pytest.raises(ValueError, match="filename"):
        AnimationJobContract.from_payload(payload)


def test_tampered_animation_scene_manifest_is_rejected(tmp_path: Path):
    from app.production.animation_job import stage_animation_render_inputs, verify_animation_inputs
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"audio")
    scenes = [{
        "animation": {"background": "crypt", "characters": [
            {"name": "Ruin", "action": "idle", "position": "center"}
        ]},
    }]
    contract, inputs = stage_animation_render_inputs(
        "episode-tamper", audio, scenes, root=tmp_path / "inbox",
        target_seconds=6, width=640, height=360, fps=6,
    )
    (inputs / contract.scenes_name).write_text("[]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="scene manifest checksum"):
        verify_animation_inputs(contract, inputs)


def test_remote_animation_handler_renders_and_uploads_verified_mp4(tmp_path: Path, monkeypatch):
    import asyncio
    import subprocess
    from app.production.animation_job import stage_animation_render_inputs
    from scripts.render_worker import build_animation_handler
    from app.animation import gpu_2d

    class FakeGPU2DRenderer:
        def __init__(self, **kwargs):
            self.width = kwargs["width"]
            self.height = kwargs["height"]
            self.fps = kwargs["fps"]

        def render(self, *, scenes, audio, output, target_seconds, subtitle_path=None):
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                f"color=c=black:s={self.width}x{self.height}:r={self.fps}:d={target_seconds}",
                "-i", str(audio), "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", str(output),
            ], check=True, capture_output=True)
            return output

    monkeypatch.setattr(gpu_2d, "GPU2DRenderer", FakeGPU2DRenderer)

    audio = tmp_path / "voice.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
        "-c:a", "pcm_s16le", str(audio),
    ], check=True, capture_output=True)
    scenes = [{
        "action": "The Warden advances through the crypt",
        "animation": {
            "background": "crypt",
            "characters": [
                {"name": "Ruin", "action": "walk", "position": "left"},
                {"name": "Radiant Champion", "action": "attack", "position": "right"},
            ],
            "effects": ["necromancy", "holy"],
            "duration_seconds": 5,
        },
    }]
    contract, controller_inputs = stage_animation_render_inputs(
        "worker-animation-e2e", audio, scenes, root=tmp_path / "controller",
        target_seconds=5, width=640, height=360, fps=6,
    )

    class FakeAgent:
        def __init__(self):
            self.work_dir = tmp_path / "worker"
            self.uploaded = None

        async def download_artifact(self, job, filename, destination):
            import shutil
            target = Path(destination)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(controller_inputs / filename, target)
            return target

        async def upload_artifact(self, job, content_id, path):
            self.uploaded = Path(path).read_bytes()
            return {"size": len(self.uploaded)}

    agent = FakeAgent()
    handler = build_animation_handler(agent)
    job = {
        "id": "worker-animation-job",
        "payload": {
            "content_id": "worker-animation-e2e",
            "animation_contract": contract.to_payload(),
        },
    }
    result = asyncio.run(handler(job))
    assert result["render_mode"] == "rigged_2d_cuda"
    assert result["artifact"] == "final.mp4"
    assert result["size_bytes"] == len(agent.uploaded)
    assert len(agent.uploaded) > 1024
    assert len(result["output_sha256"]) == 64



def test_animation_contract_defaults_to_three_minute_landscape(tmp_path: Path):
    from app.production.animation_job import stage_animation_render_inputs

    audio = tmp_path / "music.wav"
    audio.write_bytes(b"music-audio")
    scenes = [{
        "animation": {
            "background": "battlefield",
            "characters": [{"name": "Ruin", "action": "walk", "position": "center"}],
            "duration_seconds": 15,
        },
    }]
    contract, _ = stage_animation_render_inputs(
        "landscape-music-video", audio, scenes, root=tmp_path / "inbox",
    )
    assert contract.width == 1280
    assert contract.height == 720
    assert contract.width * 9 == contract.height * 16
    assert contract.target_seconds == 180


def test_animation_contract_rejects_portrait_dimensions(tmp_path: Path):
    from app.production.animation_job import stage_animation_render_inputs

    audio = tmp_path / "music.wav"
    audio.write_bytes(b"music-audio")
    scenes = [{"animation": {"characters": [{"name": "Ruin"}]}}]
    with pytest.raises(ValueError, match="16:9 landscape"):
        stage_animation_render_inputs(
            "portrait-not-allowed", audio, scenes, root=tmp_path / "inbox",
            target_seconds=180, width=720, height=1280,
        )
