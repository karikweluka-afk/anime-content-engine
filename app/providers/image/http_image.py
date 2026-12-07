import base64
import os
from pathlib import Path
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class HTTPImageAdapter(ProviderAdapter):
    """Configurable image endpoint adapter; supports URL or base64 responses."""
    def __init__(self, provider_id, base_url, path="/generate", api_key_env=None, timeout=180, default_model=None):
        self.provider_id = provider_id
        key = os.getenv(api_key_env) if api_key_env else None
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self.http = HTTPProvider(base_url.rstrip("/"), headers=headers, timeout=timeout)
        self.path = path
        self.default_model = default_model

    async def execute(self, capability, payload):
        if capability != "image_generation":
            raise ValueError(f"Unsupported capability: {capability}")
        output_path = Path(payload["output_path"]); output_path.parent.mkdir(parents=True, exist_ok=True)
        body = {k: payload[k] for k in ("prompt", "negative_prompt", "width", "height", "steps", "seed", "model") if k in payload}
        if self.default_model and "model" not in body:
            body["model"] = self.default_model
        try:
            response = await self.http.request("POST", self.path, json=body)
            content_type = response.headers.get("content-type", "")
            if content_type.startswith("image/"):
                output_path.write_bytes(response.content)
            else:
                data = response.json()
                images = data.get("data") if isinstance(data, dict) else None
                first = images[0] if isinstance(images, list) and images and isinstance(images[0], dict) else {}
                encoded = data.get("b64_json") or data.get("image") or first.get("b64_json")
                url = data.get("url") or first.get("url")
                if encoded:
                    output_path.write_bytes(base64.b64decode(encoded))
                elif url:
                    image = await self.http.request("GET", url)
                    output_path.write_bytes(image.content)
                else:
                    raise ProviderError("Image provider returned no image bytes, base64, or URL", retryable=False)
        except ProviderError:
            raise
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise ProviderError(str(exc), retryable=status is None or status == 429 or status >= 500) from exc
        return ProviderResult(output=str(output_path), usage=1)
