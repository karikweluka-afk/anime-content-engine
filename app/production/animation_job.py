"""Immutable, lease-bound input contract for remote procedural 2D animation."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from app.production.render_job import (
    _safe_content_id, _safe_filename, sha256_file, render_output_path,
)

@dataclass(frozen=True)
class AnimationJobContract:
    schema_version: int
    content_id: str
    audio_name: str
    scenes_name: str
    output_name: str
    width: int
    height: int
    fps: int
    target_seconds: int
    audio_sha256: str
    scenes_sha256: str
    subtitle_name: str | None = None
    subtitle_sha256: str | None = None

    def __post_init__(self):
        _safe_content_id(self.content_id)
        if self.schema_version != 1:
            raise ValueError("Unsupported animation contract version")
        _safe_filename(self.audio_name, suffixes={".wav", ".mp3", ".m4a", ".aac", ".flac"})
        _safe_filename(self.scenes_name, suffixes={".json"})
        _safe_filename(self.output_name, suffixes={".mp4"})
        if not (320 <= self.width <= 1920 and 180 <= self.height <= 1080):
            raise ValueError("Animation dimensions are outside supported bounds")
        if self.width * 9 != self.height * 16:
            raise ValueError("Long-form animation must use an exact 16:9 landscape aspect ratio")
        if self.width % 2 or self.height % 2 or not (6 <= self.fps <= 30):
            raise ValueError("Animation dimensions or frame rate are invalid")
        if not (5 <= self.target_seconds <= 180):
            raise ValueError("Animation duration must be between 5 and 180 seconds")
        import re
        if not re.fullmatch(r"[0-9a-f]{64}", self.audio_sha256):
            raise ValueError("Invalid audio checksum")
        if not re.fullmatch(r"[0-9a-f]{64}", self.scenes_sha256):
            raise ValueError("Invalid scene manifest checksum")
        if (self.subtitle_name is None) != (self.subtitle_sha256 is None):
            raise ValueError("Subtitle name and checksum must be supplied together")
        if self.subtitle_name is not None:
            _safe_filename(self.subtitle_name, suffixes={".srt"})
            if not re.fullmatch(r"[0-9a-f]{64}", self.subtitle_sha256):
                raise ValueError("Invalid subtitle checksum")

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "AnimationJobContract":
        expected = {
            "schema_version", "content_id", "audio_name", "scenes_name",
            "output_name", "width", "height", "fps", "target_seconds",
            "audio_sha256", "scenes_sha256", "subtitle_name", "subtitle_sha256",
        }
        if not isinstance(payload, dict) or set(payload) != expected:
            raise ValueError("Animation contract has missing or unexpected fields")
        return cls(**payload)


def stage_animation_render_inputs(
    content_id: str, audio_path: str | Path, scenes: list[dict],
    *, root: str | Path = "data/worker_artifacts", target_seconds: int = 180,
    width: int = 1280, height: int = 720, fps: int = 24,
    subtitle_path: str | Path | None = None,
) -> tuple[AnimationJobContract, Path]:
    cid = _safe_content_id(content_id)
    if not isinstance(scenes, (list, tuple)) or not 1 <= len(scenes) <= 12:
        raise ValueError("Animation must contain 1-12 scenes")
    from app.animation.rigged_2d import normalize_scene
    # Validate at staging, but retain the source scene objects. The worker's
    # Rigged2DRenderer normalizes once when rendering; serializing normalized
    # scenes here would cause a second normalization to discard their rigs.
    [normalize_scene(scene) for scene in scenes]
    audio = Path(audio_path).resolve(strict=True)
    if not audio.is_file() or audio.suffix.lower() not in {".wav", ".mp3", ".m4a", ".aac", ".flac"}:
        raise ValueError("Animation audio input is missing or unsupported")
    scene_bytes = json.dumps(list(scenes), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    content_root = (root_path / cid).resolve()
    if root_path not in content_root.parents:
        raise ValueError("Animation staging path escapes artifact root")
    inputs = content_root / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)

    audio_name = "audio-" + sha256_file(audio)[:16] + audio.suffix.lower()
    scenes_hash = __import__("hashlib").sha256(scene_bytes).hexdigest()
    scenes_name = "scenes-" + scenes_hash[:16] + ".json"

    def stage_copy(source: Path, name: str, expected_sha256: str) -> None:
        target = inputs / name
        if target.is_symlink():
            raise ValueError("Staged animation inputs cannot be symlinks")
        if target.exists():
            if sha256_file(target) != expected_sha256:
                raise FileExistsError("Staged animation input conflicts with its content hash")
            return
        fd, temp_name = tempfile.mkstemp(prefix=".stage-", dir=inputs)
        temporary = Path(temp_name)
        try:
            with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if sha256_file(temporary) != expected_sha256:
                raise RuntimeError("Animation input changed while it was being staged")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def stage_bytes(name: str, data: bytes) -> None:
        target = inputs / name
        if target.is_symlink():
            raise ValueError("Staged animation inputs cannot be symlinks")
        if target.exists():
            if sha256_file(target) != __import__("hashlib").sha256(data).hexdigest():
                raise FileExistsError("Staged animation input already exists with different bytes")
            return
        fd, temp_name = tempfile.mkstemp(prefix=".stage-", dir=inputs)
        os.close(fd)
        temporary = Path(temp_name)
        try:
            temporary.write_bytes(data)
            with temporary.open("rb") as stream:
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    audio_target = inputs / audio_name
    audio_digest = sha256_file(audio)
    stage_copy(audio, audio_name, audio_digest)
    stage_bytes(scenes_name, scene_bytes)

    subtitle_name = subtitle_hash = None
    if subtitle_path is not None:
        subtitle = Path(subtitle_path).resolve(strict=True)
        if not subtitle.is_file() or subtitle.suffix.lower() != ".srt":
            raise ValueError("Animation subtitles must be an existing .srt file")
        subtitle_hash = sha256_file(subtitle)
        subtitle_name = "captions-" + subtitle_hash[:16] + ".srt"
        stage_copy(subtitle, subtitle_name, subtitle_hash)

    contract = AnimationJobContract(
        schema_version=1, content_id=cid, audio_name=audio_name,
        scenes_name=scenes_name, output_name="final.mp4",
        width=int(width), height=int(height), fps=int(fps),
        target_seconds=int(target_seconds), audio_sha256=audio_digest,
        scenes_sha256=sha256_file(inputs / scenes_name),
        subtitle_name=subtitle_name, subtitle_sha256=subtitle_hash,
    )
    return contract, inputs


def verify_animation_inputs(contract: AnimationJobContract, directory: str | Path):
    root = Path(directory).resolve(strict=True)
    paths = [root / contract.audio_name, root / contract.scenes_name]
    if contract.subtitle_name:
        paths.append(root / contract.subtitle_name)
    resolved = [p.resolve(strict=True) for p in paths]
    if any(root not in p.parents or not p.is_file() for p in resolved):
        raise ValueError("Animation input path escapes the job directory or is missing")
    audio, scenes = resolved[:2]
    if sha256_file(audio) != contract.audio_sha256:
        raise RuntimeError("Animation audio checksum mismatch")
    if sha256_file(scenes) != contract.scenes_sha256:
        raise RuntimeError("Animation scene manifest checksum mismatch")
    subtitle = resolved[2] if contract.subtitle_name else None
    if subtitle and sha256_file(subtitle) != contract.subtitle_sha256:
        raise RuntimeError("Animation subtitle checksum mismatch")
    return audio, scenes, subtitle
