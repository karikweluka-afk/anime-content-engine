import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urljoin
from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class ACEStepAdapter(ProviderAdapter):
    """Adapter for a locally/cloud-hosted ACE-Step 1.5 API server."""
    def __init__(self, provider_id, base_url=None, api_key_env="ACESTEP_API_KEY", timeout=120):
        self.provider_id = provider_id
        self.base_url = (base_url or os.getenv("ACESTEP_BASE_URL", "http://127.0.0.1:8001")).rstrip("/")
        key = os.getenv(api_key_env)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self.http = HTTPProvider(self.base_url, headers=headers, timeout=timeout)

    async def execute(self, capability, payload):
        if capability != "music_generation":
            raise ValueError(f"Unsupported capability: {capability}")
        output_path = Path(payload["output_path"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        body = {k: v for k, v in {
            "prompt": payload.get("prompt") or payload.get("caption", ""),
            "lyrics": payload.get("lyrics", ""),
            "duration": payload.get("duration", payload.get("duration_seconds", 60)),
            "instrumental": payload.get("instrumental", False),
            "audio_format": payload.get("audio_format", "mp3"),
            "seed": payload.get("seed"),
            "inference_steps": payload.get("inference_steps"),
        }.items() if v is not None}
        try:
            response = await self.http.request("POST", "/release_task", json=body)
            data = response.json()
            task = (data.get("data") or data).get("task_id") if isinstance((data.get("data") or data), dict) else None
            if not task:
                raise ProviderError("ACE-Step did not return a task_id", retryable=False)
            deadline = asyncio.get_running_loop().time() + float(payload.get("timeout_seconds", 900))
            while asyncio.get_running_loop().time() < deadline:
                poll = await self.http.request("POST", "/query_result", json={"task_id_list": [task]})
                pdata = poll.json(); entries = (pdata.get("data") or [])
                if entries:
                    entry = entries[0]
                    status = entry.get("status")
                    if status == 2:
                        raise ProviderError(entry.get("error") or "ACE-Step generation failed", retryable=True)
                    if status == 1:
                        raw_result = entry.get("result")
                        result = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
                        if isinstance(result, list) and result:
                            file_ref = result[0].get("file")
                        elif isinstance(result, dict):
                            file_ref = result.get("file")
                        else:
                            file_ref = None
                        if not file_ref:
                            raise ProviderError("ACE-Step completed without an audio file", retryable=False)
                        audio = await self.http.request("GET", file_ref if file_ref.startswith("/") else urljoin(self.base_url + "/", file_ref))
                        output_path.write_bytes(audio.content)
                        return ProviderResult(output=str(output_path), usage=1, metadata={"task_id": task, "result": result})
                await asyncio.sleep(float(payload.get("poll_seconds", 3)))
        except ProviderError:
            raise
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise ProviderError(str(exc), retryable=status is None or status == 429 or status >= 500) from exc
        raise ProviderError("ACE-Step generation timed out", retryable=True)
