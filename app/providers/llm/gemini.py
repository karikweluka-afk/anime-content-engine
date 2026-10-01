import os
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class GeminiAdapter(ProviderAdapter):
    """Direct Gemini generateContent adapter."""

    def __init__(self, provider_id, api_key_env, model, timeout=90):
        self.provider_id = provider_id
        self.model = model
        key = os.getenv(api_key_env)
        if not key:
            raise RuntimeError(f"Missing environment variable: {api_key_env}")
        self.http = HTTPProvider(
            "https://generativelanguage.googleapis.com/v1beta",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            timeout=timeout,
        )

    async def execute(self, capability, payload):
        if capability not in {"text_generation", "research", "scripting", "fact_check"}:
            raise ValueError(f"Unsupported capability: {capability}")
        prompt = payload.get("prompt", "")
        system = payload.get("system")
        contents = []
        if system:
            contents.append({"role": "user", "parts": [{"text": system}]})
            contents.append({"role": "model", "parts": [{"text": "Understood."}]})
        contents.append({"role": "user", "parts": [{"text": prompt}]})
        body = {"contents": contents}
        if payload.get("temperature") is not None:
            body["generationConfig"] = {"temperature": payload["temperature"]}
        try:
            response = await self.http.request(
                "POST", f"/models/{payload.get('model', self.model)}:generateContent", json=body
            )
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            retryable = status is None or status == 429 or status >= 500
            raise ProviderError(str(exc), retryable=retryable) from exc
        data = response.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini returned no candidates", retryable=False)
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata", {})
        # Resource capacity is measured in requests unless a provider adapter
        # explicitly declares a token-based capacity. Token telemetry remains
        # available in metadata for later accounting.
        return ProviderResult(output=text, usage=1, metadata={"usage": usage})
