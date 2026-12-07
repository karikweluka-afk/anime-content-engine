import asyncio
from pathlib import Path
from types import SimpleNamespace

from app.providers.music.eleven_music import ElevenMusicAdapter


class FakeHTTP:
    def __init__(self):
        self.call = None

    async def request(self, method, path, **kwargs):
        self.call = (method, path, kwargs)
        return SimpleNamespace(
            content=b"\x00" * 2048,
            headers={"song-id": "song-test-123"},
        )


def test_eleven_music_builds_vocal_composition_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("UNUSED_TEST_KEY", "test-key")
    adapter = ElevenMusicAdapter("eleven-music", api_key_env="UNUSED_TEST_KEY")
    fake = FakeHTTP()
    monkeypatch.setattr(adapter, "http", fake)
    lyrics = "[Verse 1]\n" + " ".join(f"word{i}" for i in range(240)) + "\n[Chorus]\n" + " ".join(f"hook{i}" for i in range(80))
    output = tmp_path / "song.mp3"

    result = asyncio.run(adapter.execute(
        "music_generation",
        {
            "prompt": "dark cinematic trap with distorted bass and choir",
            "lyrics": lyrics,
            "duration": 180,
            "output_path": str(output),
        },
    ))

    assert output.read_bytes() == b"\x00" * 2048
    method, path, kwargs = fake.call
    assert method == "POST"
    assert path == "/v1/music"
    assert kwargs["json"]["model_id"] == "music_v2_5"
    chunks = kwargs["json"]["composition_plan"]["chunks"]
    assert len(chunks) >= 2
    assert all(3000 <= chunk["duration_ms"] <= 120000 for chunk in chunks)
    assert any("word0" in chunk["text"] for chunk in chunks)
    assert result.metadata["song_id"] == "song-test-123"
