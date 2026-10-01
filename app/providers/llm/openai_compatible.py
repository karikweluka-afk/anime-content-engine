import os
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class OpenAICompatibleAdapter(ProviderAdapter):
    """Adapter for OpenAI-compatible chat APIs such as Groq/OpenRouter."""

    def __init__(self, provider_id, base_url, api_key_env, model, timeout=90):
        self.provider_id = provider_id
        self.model = model
        key = os.getenv(api_key_env)
        if not key:
            raise RuntimeError(f"Missing environment variable: {api_key_env}")
        self.http = HTTPProvider(
            base_url,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            timeout=timeout,
        )

    async def execute(self, capability, payload):
        if capability not in {"text_generation", "research", "scripting", "fact_check"}:
            raise ValueError(f"Unsupported capability: {capability}")
        messages = payload.get("messages")
        if not messages:
            system = payload.get("system")
            user = payload.get("prompt", "")
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": user})
        body = {
            "model": payload.get("model", self.model),
            "messages": messages,
            "temperature": payload.get("temperature", 0.2),
        }
        if payload.get("max_tokens") is not None:
            body["max_tokens"] = payload["max_tokens"]
        try:
            response = await self.http.request("POST", "/chat/completions", json=body)
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            retryable = status is None or status == 429 or status >= 500
            raise ProviderError(str(exc), retryable=retryable) from exc

        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("Provider returned no choices", retryable=False)
        content = choices[0].get("message", {}).get("content", "")
        usage = data.get("usage", {})
        # Capacity is intentionally measured in requests here, because the
        # response header exposes request-rate telemetry. Token quotas are
        # tracked separately when a provider exposes reliable token limits.
        reset_at = None
        remaining = response.headers.get("x-ratelimit-remaining-requests")
        reset_hint = response.headers.get("x-ratelimit-reset-requests")
        if reset_hint:
            metadata = {"reset_hint": reset_hint}
        else:
            metadata = {}
        if remaining is not None:
            metadata["remaining_requests"] = remaining
        metadata.update({"model": body["model"], "usage": usage})
        return ProviderResult(output=content, usage=1, reset_at=reset_at, metadata=metadata)
