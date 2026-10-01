import os
from pathlib import Path
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class PlayHTAdapter(ProviderAdapter):
    """PlayHT HTTP streaming TTS adapter."""
    def __init__(self, provider_id, api_key_env="PLAYHT_API_KEY", user_id_env="PLAYHT_USER_ID", timeout=120):
        self.provider_id = provider_id
        key = os.getenv(api_key_env)
        user_id = os.getenv(user_id_env)
        if not key or not user_id:
            raise RuntimeError(f"Missing PlayHT credentials: {api_key_env}/{user_id_env}")
        self.http = HTTPProvider(
            "https://api.play.ht",
            headers={"AUTHORIZATION": key, "X-USER-ID": user_id, "Content-Type": "application/json", "Accept": "audio/wav"},
            timeout=timeout,
        )

    async def execute(self, capability, payload):
        if capability != "speech_synthesis":
            raise ValueError(f"Unsupported capability: {capability}")
        text = str(payload.get("text", "")).strip()
        voice = payload.get("voice") or os.getenv("PLAYHT_VOICE")
        output_path = Path(payload["output_path"])
        if not text or not voice:
            raise ProviderError("PlayHT requires text and voice", retryable=False)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        body = {
            "text": text,
            "voice": voice,
            "output_format": payload.get("output_format", "wav"),
            "voice_engine": payload.get("voice_engine", "PlayDialog"),
        }
        for key in ("speed", "quality"):
            if payload.get(key) is not None:
                body[key] = payload[key]
        try:
            response = await self.http.request("POST", "/api/v2/tts/stream", json=body)
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise ProviderError(str(exc), retryable=status is None or status == 429 or status >= 500,
                                consumed=status == 429) from exc
        output_path.write_bytes(response.content)
        return ProviderResult(output=str(output_path), usage=1, metadata={"voice": voice, "engine": body["voice_engine"]})
