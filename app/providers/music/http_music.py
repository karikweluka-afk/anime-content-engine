from __future__ import annotations

import base64
import json
import os
import asyncio
from pathlib import Path
from urllib.parse import urljoin

from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class HTTPMusicAdapter(ProviderAdapter):
    """Provider-neutral hosted music adapter.

    Supports synchronous JSON responses containing audio_url/audio_base64 and
    optional asynchronous task polling. Provider licensing remains a registry
    concern: the router only exposes providers marked commercial_ok when
    commercial_only=True.
    """
    def __init__(self, provider_id, base_url, api_key_env=None, generate_path="/generate", poll_path="/result", timeout=120):
        self.provider_id = provider_id
        self.base_url = base_url.rstrip("/")
        headers = {"Content-Type": "application/json"}
        if api_key_env and os.getenv(api_key_env):
            headers["Authorization"] = f"Bearer {os.getenv(api_key_env)}"
        self.http = HTTPProvider(self.base_url, headers=headers, timeout=timeout)
        self.generate_path = generate_path
        self.poll_path = poll_path

    async def execute(self, capability, payload):
        if capability != "music_generation":
            raise ValueError(f"Unsupported capability: {capability}")
        output_path = Path(payload["output_path"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        body = {k: v for k, v in {
            "prompt": payload.get("prompt") or payload.get("caption", ""),
            "lyrics": payload.get("lyrics", ""),
            "duration": payload.get("duration", payload.get("duration_seconds", 180)),
            "instrumental": payload.get("instrumental", False),
            "format": payload.get("audio_format", "mp3"),
        }.items() if v is not None}
        try:
            response = await self.http.request("POST", self.generate_path, json=body)
            data = response.json()
            audio_url = data.get("audio_url") or data.get("url")
            encoded = data.get("audio_base64")
            if encoded:
                output_path.write_bytes(base64.b64decode(encoded))
            elif audio_url:
                audio = await self.http.request("GET", audio_url if audio_url.startswith("/") else urljoin(self.base_url + "/", audio_url))
                output_path.write_bytes(audio.content)
            else:
                task_id = data.get("task_id") or (data.get("data") or {}).get("task_id")
                if not task_id:
                    raise ProviderError("Hosted music provider returned no audio or task id", retryable=False)
                deadline = asyncio.get_running_loop().time() + float(payload.get("timeout_seconds", 900))
                while asyncio.get_running_loop().time() < deadline:
                    poll = await self.http.request("GET", f"{self.poll_path}/{task_id}")
                    pdata = poll.json()
                    audio_url = pdata.get("audio_url") or pdata.get("url")
                    if audio_url:
                        audio = await self.http.request("GET", audio_url if audio_url.startswith("/") else urljoin(self.base_url + "/", audio_url))
                        output_path.write_bytes(audio.content)
                        break
                    status = str(pdata.get("status", "")).lower()
                    if status in {"failed", "error", "cancelled"}:
                        raise ProviderError(str(pdata.get("error") or "Hosted music generation failed"), retryable=True)
                    await asyncio.sleep(float(payload.get("poll_seconds", 3)))
                else:
                    raise ProviderError("Hosted music generation timed out", retryable=True)
            if not output_path.exists() or output_path.stat().st_size == 0:
                raise ProviderError("Hosted music provider returned empty audio", retryable=False)
            return ProviderResult(output=str(output_path), usage=1, metadata={"provider": self.provider_id})
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(str(exc), retryable=True) from exc
