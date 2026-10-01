import os
import io
import wave
from pathlib import Path
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class ElevenLabsAdapter(ProviderAdapter):
    """ElevenLabs TTS adapter. Converts PCM output into a real WAV container."""
    def __init__(self, provider_id, api_key_env="ELEVENLABS_API_KEY", model="eleven_multilingual_v2", timeout=120):
        self.provider_id = provider_id
        self.model = model
        key = os.getenv(api_key_env)
        if not key:
            raise RuntimeError(f"Missing environment variable: {api_key_env}")
        self.http = HTTPProvider(
            "https://api.elevenlabs.io/v1",
            headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/pcm"},
            timeout=timeout,
        )

    async def execute(self, capability, payload):
        if capability != "speech_synthesis":
            raise ValueError(f"Unsupported capability: {capability}")
        text = str(payload.get("text", "")).strip()
        voice = payload.get("voice") or os.getenv("ELEVENLABS_VOICE_ID")
        output_path = Path(payload["output_path"])
        if not text or not voice:
            raise ProviderError("ElevenLabs requires text and voice", retryable=False)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_format = payload.get("output_format", "pcm_16000")
        body = {"text": text, "model_id": payload.get("model", self.model)}
        if payload.get("voice_settings"):
            body["voice_settings"] = payload["voice_settings"]
        try:
            response = await self.http.request(
                "POST", f"/text-to-speech/{voice}",
                params={"output_format": output_format}, json=body,
            )
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise ProviderError(str(exc), retryable=status is None or status == 429 or status >= 500,
                                consumed=status == 429) from exc
        if output_format.startswith("pcm_"):
            sample_rate = int(output_format.split("_")[1])
            with wave.open(str(output_path), "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(sample_rate)
                wav.writeframes(response.content)
        else:
            output_path.write_bytes(response.content)
        return ProviderResult(output=str(output_path), usage=1,
                              metadata={"model": body["model_id"], "voice": voice, "format": output_format})
