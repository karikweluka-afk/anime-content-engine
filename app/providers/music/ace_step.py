"""ACE-Step 1.5 asynchronous HTTP music-generation adapter.

The controller talks to a separately hosted ACE-Step API. Model weights and GPU
inference stay on the worker; generated audio is downloaded to the controller's
configured asset directory.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class ACEStepAdapter(ProviderAdapter):
    """Adapter for the native ACE-Step 1.5 asynchronous API."""

    def __init__(
        self,
        provider_id,
        base_url=None,
        api_key_env="ACESTEP_API_KEY",
        timeout=120,
        *,
        model="acestep-v15-turbo",
        thinking=False,
        use_format=False,
        vocal_language="en",
    ):
        self.provider_id = provider_id
        self.base_url = (
            base_url or os.getenv("ACESTEP_BASE_URL", "http://127.0.0.1:8001")
        ).rstrip("/")
        key = os.getenv(api_key_env)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self.http = HTTPProvider(self.base_url, headers=headers, timeout=timeout)
        self.model = model
        self.thinking = bool(thinking)
        self.use_format = bool(use_format)
        self.vocal_language = vocal_language

    @staticmethod
    def _unwrap(data):
        if not isinstance(data, dict):
            return data
        if data.get("error"):
            raise ProviderError(
                f"ACE-Step API error: {data['error']}", retryable=False
            )
        return data.get("data", data)

    def _audio_url(self, file_ref):
        if not isinstance(file_ref, str) or not file_ref.strip():
            raise ProviderError(
                "ACE-Step completed without an audio file URL", retryable=False,
                consumed=True,
            )
        url = urljoin(self.base_url + "/", file_ref.strip())
        base = urlsplit(self.base_url)
        target = urlsplit(url)
        # The generation service must not be able to make the controller fetch
        # arbitrary URLs from a task result (SSRF / credential-forwarding risk).
        if target.scheme not in {"http", "https"} or target.netloc != base.netloc:
            raise ProviderError(
                "ACE-Step returned an audio URL outside its configured server",
                retryable=False,
                consumed=True,
            )
        return url

    async def execute(self, capability, payload):
        if capability != "music_generation":
            raise ValueError(f"Unsupported capability: {capability}")

        try:
            duration = int(payload.get("duration", payload.get("duration_seconds", 180)))
        except (TypeError, ValueError) as exc:
            raise ProviderError("ACE-Step duration must be an integer", retryable=False) from exc
        if not 10 <= duration <= 600:
            raise ProviderError(
                "ACE-Step duration must be between 10 and 600 seconds",
                retryable=False,
            )

        output_path = Path(payload["output_path"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        body = {
            "prompt": str(payload.get("prompt") or payload.get("caption") or ""),
            "lyrics": str(payload.get("lyrics") or ""),
            "audio_duration": duration,
            "audio_format": str(payload.get("audio_format") or "mp3"),
            "model": str(payload.get("model") or self.model),
            "thinking": bool(payload.get("thinking", self.thinking)),
            "use_format": bool(payload.get("use_format", self.use_format)),
            "vocal_language": str(payload.get("vocal_language") or self.vocal_language),
        }
        optional_fields = {
            "seed": payload.get("seed"),
            "inference_steps": payload.get("inference_steps"),
            "bpm": payload.get("bpm"),
            "key_scale": payload.get("key_scale"),
            "time_signature": payload.get("time_signature"),
        }
        body.update({key: value for key, value in optional_fields.items() if value is not None})

        timeout_seconds = max(1.0, float(payload.get("timeout_seconds", 1800)))
        poll_seconds = max(0.5, float(payload.get("poll_seconds", 3)))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        task_id = None

        try:
            submitted = await self.http.request("POST", "/release_task", json=body)
            submission = self._unwrap(submitted.json())
            task_id = submission.get("task_id") if isinstance(submission, dict) else None
            if not task_id:
                raise ProviderError(
                    "ACE-Step did not return a task_id", retryable=False
                )

            last_poll_error = None
            while loop.time() < deadline:
                try:
                    poll_response = await self.http.request(
                        "POST", "/query_result", json={"task_id_list": [task_id]}
                    )
                    poll_data = self._unwrap(poll_response.json())
                    entries = poll_data if isinstance(poll_data, list) else []
                    last_poll_error = None
                except ProviderError as exc:
                    # A task was already accepted; never refund/requeue it just
                    # because the server reports an error while polling.
                    raise ProviderError(
                        str(exc), retryable=False, consumed=True
                    ) from exc
                except Exception as exc:
                    # The generation task already exists. Retry transient poll
                    # failures without submitting a duplicate generation task.
                    status_code = getattr(
                        getattr(exc, "response", None), "status_code", None
                    )
                    if status_code is not None and status_code < 500 and status_code != 429:
                        raise ProviderError(
                            f"ACE-Step task polling failed: {exc}",
                            retryable=False,
                            consumed=True,
                        ) from exc
                    last_poll_error = str(exc)
                    await asyncio.sleep(min(poll_seconds, max(0, deadline - loop.time())))
                    continue

                if entries:
                    entry = entries[0]
                    status = entry.get("status")
                    if status in (2, "2", "failed"):
                        raise ProviderError(
                            entry.get("error") or entry.get("status_message")
                            or "ACE-Step generation failed",
                            retryable=False,
                            consumed=True,
                        )
                    if status in (1, "1", "succeeded", "success"):
                        raw_result = entry.get("result")
                        result = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
                        if isinstance(result, list):
                            result_item = result[0] if result else {}
                        elif isinstance(result, dict):
                            result_item = result
                        else:
                            result_item = {}
                        audio_url = self._audio_url(result_item.get("file"))
                        audio_response = await self.http.request("GET", audio_url)
                        audio_bytes = audio_response.content
                        if not audio_bytes or len(audio_bytes) < 1024:
                            raise ProviderError(
                                "ACE-Step returned an empty or invalid audio file",
                                retryable=False,
                                consumed=True,
                            )
                        temporary_path = output_path.with_name(output_path.name + ".part")
                        try:
                            temporary_path.write_bytes(audio_bytes)
                            temporary_path.replace(output_path)
                        finally:
                            if temporary_path.exists():
                                temporary_path.unlink()
                        metadata = {
                            "task_id": task_id,
                            "result": result_item,
                            "model": body["model"],
                            "thinking": body["thinking"],
                            "audio_format": body["audio_format"],
                        }
                        return ProviderResult(
                            output=str(output_path),
                            usage=1,
                            metadata=metadata,
                        )

                await asyncio.sleep(min(poll_seconds, max(0, deadline - loop.time())))

            detail = f"; last polling error: {last_poll_error}" if last_poll_error else ""
            raise ProviderError(
                f"ACE-Step generation timed out after {timeout_seconds:g} seconds{detail}",
                retryable=False,
                consumed=True,
            )
        except ProviderError:
            raise
        except Exception as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            # Submission failures happen before a task ID is known. Once a task
            # ID exists, avoid retrying the whole generation and creating a
            # second expensive job.
            consumed = task_id is not None
            retryable = status_code == 429 or status_code is None or status_code >= 500
            if consumed:
                retryable = False
            raise ProviderError(
                f"ACE-Step request failed: {exc}",
                retryable=retryable,
                consumed=consumed,
                cooldown_seconds=60 if status_code == 429 else None,
            ) from exc
