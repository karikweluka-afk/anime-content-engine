"""Parse provider quota/reset headers into durable UTC timestamps."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from app.providers.base import ProviderError


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)", re.I)


def duration_seconds(value: str | None) -> float | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    matches = list(_DURATION.finditer(raw))
    if not matches or "".join(match.group(0) for match in matches).lower() != raw.lower().replace(" ", ""):
        return None
    factors = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
    return sum(float(match.group(1)) * factors[match.group(2).lower()] for match in matches)


def reset_at_from_headers(headers) -> str | None:
    groq_reset = headers.get("x-ratelimit-reset-requests")
    openrouter_reset = headers.get("x-ratelimit-reset")
    raw = groq_reset or openrouter_reset
    if not raw:
        return None
    if openrouter_reset and not groq_reset:
        # OpenRouter documents X-RateLimit-Reset as Unix epoch milliseconds.
        try:
            epoch = float(openrouter_reset)
            if epoch > 1_000_000_000_000:
                epoch /= 1000.0
            if epoch > 1_000_000_000:
                return datetime.fromtimestamp(epoch, timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    seconds = duration_seconds(raw)
    if seconds is not None:
        return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        try:
            parsed = parsedate_to_datetime(str(raw))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError):
            return None


def provider_error(exc: Exception, *, default_cooldown: int = 30) -> ProviderError:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    headers = getattr(response, "headers", {}) or {}
    retryable = status is None or status in {408, 425, 429} or (status is not None and status >= 500)
    reset_at = reset_at_from_headers(headers)
    cooldown = duration_seconds(headers.get("retry-after"))
    if cooldown is None and reset_at:
        try:
            cooldown = max(1.0, (datetime.fromisoformat(reset_at) - datetime.now(timezone.utc)).total_seconds())
        except ValueError:
            cooldown = None
    if retryable and cooldown is None:
        cooldown = float(default_cooldown)
    return ProviderError(
        str(exc),
        retryable=retryable,
        reset_at=reset_at,
        cooldown_seconds=cooldown if retryable else None,
    )
