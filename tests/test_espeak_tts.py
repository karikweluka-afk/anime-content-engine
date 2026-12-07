import asyncio
from pathlib import Path
from types import SimpleNamespace

from app.providers.tts.espeak import EspeakTTSAdapter


def test_espeak_adapter_writes_wav_without_external_quota(tmp_path, monkeypatch):
    async def fake_to_thread(func, command, **kwargs):
        output = Path(command[command.index("-w") + 1])
        output.write_bytes(b"RIFF" + b"\0" * 128)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr("app.providers.tts.espeak.shutil.which", lambda name: "/usr/bin/espeak-ng")
    monkeypatch.setattr("app.providers.tts.espeak.asyncio.to_thread", fake_to_thread)

    output = tmp_path / "narration.wav"
    result = asyncio.run(EspeakTTSAdapter().execute(
        "speech_synthesis",
        {"text": "A new chapter changes everything.", "voice": "default", "output_path": str(output)},
    ))

    assert output.exists()
    assert output.stat().st_size > 44
    assert result.output == str(output)
    assert result.usage == 0
    assert result.metadata["offline"] is True
