import json
from unittest.mock import patch

import pytest

from app.publishing.media_qc import MediaQCError, inspect_media


def test_music_media_with_silent_audio_is_rejected(tmp_path):
    media = tmp_path / "silent.mp4"
    media.write_bytes(b"x" * 8192)
    probe = json.dumps({
        "format": {"duration": "15.0"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    })
    with patch("app.publishing.media_qc._run", side_effect=[
        probe,
        "RMS level dB: -91.0\nRMS level dB: -91.0\n",
    ]):
        with pytest.raises(MediaQCError, match="silent or too quiet"):
            inspect_media(media, require_audio=True)


def test_music_media_with_audible_audio_passes(tmp_path):
    media = tmp_path / "audible.mp4"
    media.write_bytes(b"x" * 8192)
    probe = json.dumps({
        "format": {"duration": "15.0"},
        "streams": [
            {"codec_type": "video", "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    })
    with patch("app.publishing.media_qc._run", side_effect=[
        probe,
        "RMS level dB: -18.0\nRMS level dB: -19.0\n",
    ]):
        report = inspect_media(media, require_audio=True)
    assert report["ok"] is True
    assert report["audio_rms_db"] == -19.0
