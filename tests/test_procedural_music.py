import asyncio
import shutil

import pytest

from app.providers.music.procedural import ProceduralMusicAdapter


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is required for MP3 encoding")
def test_procedural_music_creates_original_instrumental_mp3(tmp_path):
    output = tmp_path / "instrumental.mp3"
    adapter = ProceduralMusicAdapter()

    result = asyncio.run(adapter.execute(
        "music_generation",
        {
            "output_path": str(output),
            "prompt": "dark cinematic underground trap, distorted 808s, 130 BPM",
            "lyrics": "These lyrics must not be sung by the instrumental fallback",
            "duration": 30,
        },
    ))

    assert output.is_file()
    assert output.stat().st_size > 1024
    assert result.output == str(output)
    assert result.usage == 0
    assert result.metadata["instrumental"] is True
    assert result.metadata["lyrics_used"] is False
    assert result.metadata["generation_method"] == "original_procedural_synthesis"
    assert result.metadata["commercial_use_basis"] == "original_synthesis_no_external_samples_or_model_weights"
    assert result.metadata["bpm"] == 130
