import os
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class BraveSearchAdapter(ProviderAdapter):
    def __init__(self, provider_id, api_key_env="BRAVE_SEARCH_API_KEY", timeout=30):
        self.provider_id = provider_id
        key = os.getenv(api_key_env)
        if not key:
            raise RuntimeError(f"Missing environment variable: {api_key_env}")
        self.http = HTTPProvider(
            "https://api.search.brave.com/res/v1",
            headers={"X-Subscription-Token": key, "Accept": "application/json"},
            timeout=timeout,
        )

    async def execute(self, capability, payload):
        if capability not in {"web_search", "research"}:
            raise ValueError(f"Unsupported capability: {capability}")
        query = payload["query"]
        try:
            response = await self.http.request(
                "GET", "/web/search", params={"q": query, "count": payload.get("count", 10)}
            )
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            retryable = status is None or status == 429 or status >= 500
            raise ProviderError(str(exc), retryable=retryable) from exc
        data = response.json()
        results = []
        for item in data.get("web", {}).get("results", []):
            results.append({"title": item.get("title"), "url": item.get("url"), "description": item.get("description")})
        return ProviderResult(output=results, usage=1)
