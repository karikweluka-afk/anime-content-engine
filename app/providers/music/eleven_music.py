"""Eleven Music API adapter for section-based vocal song generation."""
from __future__ import annotations

import os
import math
import re
from pathlib import Path

from app.providers.base import ProviderAdapter, ProviderError, ProviderResult
from app.providers.http import HTTPProvider


class ElevenMusicAdapter(ProviderAdapter):
    def __init__(self, provider_id, api_key_env="ELEVENLABS_API_KEY", model="music_v2_5", timeout=900):
        self.provider_id = provider_id
        api_key = os.getenv(api_key_env)
        if not api_key:
            raise RuntimeError(f"Missing {api_key_env}")
        headers = {"Content-Type": "application/json", "xi-api-key": api_key}
        self.http = HTTPProvider("https://api.elevenlabs.io", headers=headers, timeout=timeout)
        self.model = model

    @staticmethod
    def _sections(lyrics: str):
        sections = []
        current_label = "[Verse 1]"
        current_lines = []
        for line in str(lyrics or "").splitlines():
            value = line.strip()
            if not value:
                continue
            if value.startswith("[") and value.endswith("]") and len(value) <= 80:
                if current_lines:
                    sections.append((current_label, "\n".join(current_lines)))
                current_label = value
                current_lines = []
            else:
                current_lines.append(value)
        if current_lines:
            sections.append((current_label, "\n".join(current_lines)))
        if not sections and str(lyrics or "").strip():
            sections = [("[Verse 1]", str(lyrics).strip())]
        return sections

    @classmethod
    def _composition_plan(cls, lyrics: str, prompt: str, duration_seconds: int):
        sections = cls._sections(lyrics)
        if not sections:
            raise ProviderError("Eleven Music requires non-empty lyrics", retryable=False)

        # Split oversized sections so no individual composition chunk exceeds
        # the documented 120-second limit.
        chunks_text = []
        for label, text in sections:
            words = text.split()
            if not words:
                continue
            parts = max(1, (len(words) + 179) // 180, math.ceil(duration_seconds / 120))
            per_part = max(1, (len(words) + parts - 1) // parts)
            for index in range(0, len(words), per_part):
                suffix = f" (part {len(chunks_text) + 1})" if parts > 1 else ""
                chunks_text.append((label + suffix, " ".join(words[index:index + per_part])))

        if len(chunks_text) > 30:
            raise ProviderError("Lyrics contain too many sections for one composition plan", retryable=False)

        total_words = sum(max(1, len(text.split())) for _, text in chunks_text)
        remaining_ms = max(3000, int(duration_seconds) * 1000)
        chunks = []
        for index, (label, text) in enumerate(chunks_text):
            if index == len(chunks_text) - 1:
                duration_ms = remaining_ms
            else:
                duration_ms = round(int(duration_seconds) * 1000 * len(text.split()) / total_words)
                duration_ms = max(3000, min(120000, duration_ms))
                remaining_ms -= duration_ms
            if duration_ms > 120000:
                duration_ms = 120000
            duration_ms = max(3000, duration_ms)
            chunks.append({
                "text": f"{label}\n{text}",
                "duration_ms": duration_ms,
                "positive_styles": [
                    str(prompt)[:800],
                    "dark underground rap and phonk-trap production",
                    "distorted 808 sub-bass",
                    "hard-hitting trap drums around 130 BPM",
                    "cinematic choir layers and ominous bells",
                    "aggressive but intelligible rap vocals",
                    "dark, tense, emotionally driven atmosphere",
                    "original melodic motifs and polished modern mix",
                ],
                "negative_styles": ["imitating a named recording artist", "interpolating copyrighted songs"],
                "context_adherence": "high",
            })
        return {"chunks": chunks}

    async def execute(self, capability, payload):
        if capability != "music_generation":
            raise ValueError(f"Unsupported capability: {capability}")
        output = Path(payload["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        duration = max(3, min(600, int(payload.get("duration", 180))))
        model = str(payload.get("model_id") or self.model)
        if model not in {"music_v2", "music_v2_5"}:
            raise ProviderError("Eleven Music adapter requires music_v2 or music_v2_5", retryable=False)

        plan = self._composition_plan(
            payload.get("lyrics", ""),
            payload.get("prompt", ""),
            duration,
        )
        body = {"composition_plan": plan, "model_id": model}
        try:
            response = await self.http.request(
                "POST",
                "/v1/music",
                params={"output_format": "mp3_48000_192"},
                json=body,
            )
            if not response.content or len(response.content) < 1024:
                raise ProviderError("Eleven Music returned empty or invalid audio", retryable=False)
            output.write_bytes(response.content)
        except ProviderError:
            raise
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise ProviderError(
                str(exc),
                retryable=status is None or status == 429 or status >= 500,
                cooldown_seconds=60 if status == 429 else None,
            ) from exc

        return ProviderResult(
            output=str(output),
            usage=1,
            metadata={
                "song_id": response.headers.get("song-id"),
                "model_id": model,
                "composition_chunks": len(plan["chunks"]),
                "commercial_terms": "paid_subscription_required",
            },
        )
