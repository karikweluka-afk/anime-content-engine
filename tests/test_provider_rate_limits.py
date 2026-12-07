from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.providers.limits import duration_seconds, provider_error, reset_at_from_headers


def test_duration_parser_handles_provider_reset_format():
    assert duration_seconds("2m59.56s") == pytest.approx(179.56)
    assert duration_seconds("7.66s") == pytest.approx(7.66)
    assert duration_seconds("500ms") == pytest.approx(0.5)
    assert duration_seconds("nonsense") is None


def test_provider_error_uses_retry_after_and_disables_auth_errors():
    rate_limited = httpx.Response(
        429, headers={"retry-after": "12", "x-ratelimit-reset-requests": "1m"}
    )
    error = provider_error(httpx.HTTPStatusError("limited", request=httpx.Request("GET", "https://x"), response=rate_limited))
    assert error.retryable is True
    assert error.cooldown_seconds == 12
    assert error.reset_at is not None

    denied = httpx.Response(403, request=httpx.Request("GET", "https://x"))
    error = provider_error(httpx.HTTPStatusError("denied", request=httpx.Request("GET", "https://x"), response=denied))
    assert error.retryable is False
    assert error.cooldown_seconds is None


def test_reset_header_becomes_absolute_utc_timestamp():
    result = reset_at_from_headers({"x-ratelimit-reset-requests": "5s"})
    parsed = datetime.fromisoformat(result)
    assert parsed.tzinfo is not None
    assert parsed > datetime.now(timezone.utc)
    assert parsed < datetime.now(timezone.utc) + timedelta(seconds=10)


def test_openai_compatible_adapter_persists_quota_headers(monkeypatch):
    import asyncio
    from app.providers.llm import openai_compatible as module

    class Response:
        headers = {
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-reset-requests": "1h",
        }
        def json(self):
            return {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 4}}

    class FakeHTTP:
        def __init__(self, *args, **kwargs):
            pass
        async def request(self, *args, **kwargs):
            return Response()

    monkeypatch.setenv("TEST_PROVIDER_KEY", "test")
    monkeypatch.setattr(module, "HTTPProvider", FakeHTTP)
    adapter = module.OpenAICompatibleAdapter("test", "https://api.example.test", "TEST_PROVIDER_KEY", "test-model")
    _, result = (None, asyncio.run(adapter.execute("text_generation", {"prompt": "hi"})))
    assert result.output == "OK"
    assert result.metadata["remaining_requests"] == "0"
    assert result.metadata["limit_requests"] == "1000"
    assert result.reset_at is not None
