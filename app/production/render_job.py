"""Validated, content-addressed contract for remote FFmpeg rendering.

The controller stages immutable inputs and stores the exact contract in the
render job payload. Workers never receive controller filesystem paths.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_ALLOWED_INPUT_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".png", ".jpg", ".jpeg", ".webp"}
_ALLOWED_OUTPUT_SUFFIXES = {".mp4"}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_content_id(value: str) -> str:
    value = str(value)
    if not _CONTENT_ID.fullmatch(value) or value in {".", ".."}:
        raise ValueError("Invalid content_id")
    return value


def _safe_filename(value: str, *, suffixes: set[str]) -> str:
    name = str(value)
    path = Path(name)
    if (not name or path.name != name or name in {".", ".."}
            or "/" in name or "\\" in name or path.suffix.lower() not in suffixes):
        raise ValueError("Invalid artifact filename")
    return name


@dataclass(frozen=True)
class RenderJobContract:
    schema_version: int
    content_id: str
    audio_name: str
    visual_names: tuple[str, ...]
    output_name: str
    width: int
    height: int
    fps: int
    target_seconds: int
    audio_sha256: str
    visual_sha256: tuple[str, ...]

    def __post_init__(self) -> None:
        _safe_content_id(self.content_id)
        if self.schema_version != 1:
            raise ValueError("Unsupported render contract version")
        _safe_filename(self.audio_name, suffixes={".wav", ".mp3", ".m4a", ".aac", ".flac"})
        if not self.visual_names or len(self.visual_names) > 24:
            raise ValueError("Render contract must contain 1-24 visual inputs")
        for name in self.visual_names:
            _safe_filename(name, suffixes={".png", ".jpg", ".jpeg", ".webp"})
        _safe_filename(self.output_name, suffixes=_ALLOWED_OUTPUT_SUFFIXES)
        if len(set(self.visual_names)) != len(self.visual_names):
            raise ValueError("Visual input names must be unique")
        if not (256 <= self.width <= 2160 and 256 <= self.height <= 3840):
            raise ValueError("Render dimensions are outside supported bounds")
        if not (12 <= self.fps <= 60 and 1 <= self.target_seconds <= 3600):
            raise ValueError("Invalid render frame rate or duration")
        if not _SHA256.fullmatch(self.audio_sha256):
            raise ValueError("Invalid audio checksum")
        if len(self.visual_sha256) != len(self.visual_names):
            raise ValueError("Visual checksum count does not match visual inputs")
        if any(not _SHA256.fullmatch(value) for value in self.visual_sha256):
            raise ValueError("Invalid visual checksum")

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["visual_names"] = list(self.visual_names)
        payload["visual_sha256"] = list(self.visual_sha256)
        return payload

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "RenderJobContract":
        if not isinstance(payload, dict):
            raise ValueError("Render contract must be an object")
        expected = {
            "schema_version", "content_id", "audio_name", "visual_names",
            "output_name", "width", "height", "fps", "target_seconds",
            "audio_sha256", "visual_sha256",
        }
        if set(payload) != expected:
            raise ValueError("Render contract has missing or unexpected fields")
        if not isinstance(payload["visual_names"], list) or not isinstance(payload["visual_sha256"], list):
            raise ValueError("Render input names and checksums must be arrays")
        return cls(
            schema_version=int(payload["schema_version"]),
            content_id=str(payload["content_id"]),
            audio_name=str(payload["audio_name"]),
            visual_names=tuple(str(x) for x in payload["visual_names"]),
            output_name=str(payload["output_name"]),
            width=int(payload["width"]), height=int(payload["height"]),
            fps=int(payload["fps"]), target_seconds=int(payload["target_seconds"]),
            audio_sha256=str(payload["audio_sha256"]),
            visual_sha256=tuple(str(x) for x in payload["visual_sha256"]),
        )


def stage_render_inputs(
    content_id: str,
    audio_path: str | Path,
    visual_paths: list[str | Path] | tuple[str | Path, ...],
    *,
    root: str | Path = "data/worker_artifacts",
    target_seconds: int = 50,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> tuple[RenderJobContract, Path]:
    """Copy inputs into a content-scoped staging directory using stable names."""
    cid = _safe_content_id(content_id)
    audio = Path(audio_path).resolve(strict=True)
    visuals = [Path(p).resolve(strict=True) for p in visual_paths]
    if not audio.is_file() or not visuals or any(not p.is_file() for p in visuals):
        raise FileNotFoundError("One or more render inputs are missing")
    if len(visuals) > 24:
        raise ValueError("Too many visual inputs")
    if audio.suffix.lower() not in {".wav", ".mp3", ".m4a", ".aac", ".flac"}:
        raise ValueError("Unsupported audio input format")
    if any(p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} for p in visuals):
        raise ValueError("Unsupported visual input format")

    base = Path(root).resolve()
    base.mkdir(parents=True, exist_ok=True)
    content_root = (base / cid).resolve()
    if base not in content_root.parents:
        raise ValueError("Content staging path escapes artifact root")
    inputs = content_root / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)

    audio_name = "audio" + audio.suffix.lower()
    visual_names = tuple(f"visual-{index:02d}" + p.suffix.lower() for index, p in enumerate(visuals))
    staged = [(audio, inputs / audio_name), *zip(visuals, (inputs / n for n in visual_names))]
    for source, destination in staged:
        if destination.exists():
            if sha256_file(destination) != sha256_file(source):
                raise FileExistsError(f"Staged input already exists with different content: {destination.name}")
        else:
            fd, temporary_name = tempfile.mkstemp(prefix=".stage-", dir=inputs)
            os.close(fd)
            temporary = Path(temporary_name)
            try:
                shutil.copyfile(source, temporary)
                with temporary.open("rb") as stream:
                    os.fsync(stream.fileno())
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)

    contract = RenderJobContract(
        schema_version=1, content_id=cid, audio_name=audio_name,
        visual_names=visual_names, output_name="final.mp4",
        width=int(width), height=int(height), fps=int(fps),
        target_seconds=int(target_seconds), audio_sha256=sha256_file(inputs / audio_name),
        visual_sha256=tuple(sha256_file(inputs / name) for name in visual_names),
    )
    return contract, inputs


def verify_render_inputs(contract: RenderJobContract, directory: str | Path) -> tuple[Path, list[Path]]:
    root = Path(directory).resolve(strict=True)
    audio = (root / contract.audio_name).resolve(strict=True)
    visuals = [(root / name).resolve(strict=True) for name in contract.visual_names]
    if root not in audio.parents or any(root not in p.parents for p in visuals):
        raise ValueError("Render input path escapes the job directory")
    if not audio.is_file() or any(not p.is_file() for p in visuals):
        raise FileNotFoundError("Render input file is missing")
    if sha256_file(audio) != contract.audio_sha256:
        raise RuntimeError("Audio input checksum mismatch")
    for path, expected in zip(visuals, contract.visual_sha256):
        if sha256_file(path) != expected:
            raise RuntimeError(f"Visual input checksum mismatch: {path.name}")
    return audio, visuals


def render_output_path(root: str | Path, content_id: str, job_id: str, output_name: str) -> Path:
    cid = _safe_content_id(content_id)
    jid = _safe_content_id(job_id)
    name = _safe_filename(output_name, suffixes=_ALLOWED_OUTPUT_SUFFIXES)
    base = Path(root).resolve()
    target_dir = (base / cid / "renders" / jid).resolve()
    if base not in target_dir.parents:
        raise ValueError("Render output path escapes artifact root")
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / name
