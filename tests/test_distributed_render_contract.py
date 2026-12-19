from __future__ import annotations

import hashlib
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
