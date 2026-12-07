"""Low-resource offline TTS fallback using the system eSpeak NG executable."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.providers.base import ProviderAdapter, ProviderError, ProviderResult


class EspeakTTSAdapter(ProviderAdapter):
    def __init__(self, provider_id="espeak-local", binary=None):
        self.provider_id = provider_id
        self.binary = binary

    async def execute(self, capability, payload):
        if capability != "speech_synthesis":
            raise ValueError(f"Unsupported capability: {capability}")
        binary = self.binary or shutil.which("espeak-ng") or shutil.which("espeak")
        if not binary:
            raise ProviderError("eSpeak NG is not installed; install the espeak-ng system package", retryable=False)

        text = str(payload.get("text") or "").strip()
        if not text:
            raise ProviderError("TTS text is empty", retryable=False)

        output = Path(payload["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        voice = str(payload.get("voice") or os.getenv("ESPEAK_VOICE", "en-us"))
        if voice == "default":
            voice = os.getenv("ESPEAK_VOICE", "en-us")
        if not voice.replace("-", "").replace("_", "").isalnum():
            raise ProviderError("Invalid eSpeak voice identifier", retryable=False)
        target_duration = payload.get("duration_seconds")
        if target_duration and float(target_duration) > 0:
            # Match the requested short duration from word count instead of
            # letting the local fallback silently render a much shorter clip.
            speed = round(len(text.split()) * 60 / float(target_duration))
        else:
            speed = int(payload.get("speed", os.getenv("ESPEAK_SPEED", "165")))
        speed = max(80, min(300, speed))

        temp_name = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as source:
                source.write(text)
                temp_name = source.name
            command = [binary, "-v", voice, "-s", str(speed), "-w", str(output), "-f", temp_name]
            completed = await asyncio.to_thread(
                subprocess.run,
                command,
                check=False,
                capture_output=True,
                text=True,
            )
            if completed.returncode != 0:
                raise ProviderError(
                    "eSpeak NG failed: " + (completed.stderr or completed.stdout or "unknown error")[-1000:],
                    retryable=False,
                )
        finally:
            if temp_name:
                Path(temp_name).unlink(missing_ok=True)

        if not output.is_file() or output.stat().st_size < 44:
            raise ProviderError("eSpeak NG did not create a valid WAV output", retryable=False)
        return ProviderResult(
            output=str(output),
            usage=0,
            metadata={"offline": True, "engine": "espeak-ng", "voice": voice, "commercial_use": "system-package-license"},
        )
