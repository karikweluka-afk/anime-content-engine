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


def test_provider_registry_recovers_after_transient_cooldown(tmp_path, monkeypatch):
    import app.database.database as database
    from app.database.database import initialize
    from app.providers.registry import ProviderRegistry

    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "provider-cooldown.db")
    initialize()
    registry = ProviderRegistry()
    registry.register("transient", "llm", "mock", ["text_generation"], "commercial_ok")
    expired = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    registry.set_capacity("transient", remaining=5, health="degraded", cooldown_until=expired)

    available = registry.available("text_generation")
    assert [row["id"] for row in available] == ["transient"]
    assert available[0]["health"] == "healthy"


def test_provider_registry_restores_quota_at_reset_without_reenabling_disabled_provider(tmp_path, monkeypatch):
    import app.database.database as database
    from app.database.database import initialize
    from app.providers.registry import ProviderRegistry

    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "provider-reset.db")
    initialize()
    registry = ProviderRegistry()
    registry.register("limited", "llm", "mock", ["text_generation"], "commercial_ok")
    expired = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    registry.set_capacity(
        "limited", remaining=0, limit_value=10, reset_at=expired, health="degraded"
    )
    available = registry.available("text_generation")
    assert len(available) == 1
    assert available[0]["remaining"] == 10
    assert available[0]["health"] == "healthy"

    registry.register("disabled", "llm", "mock", ["text_generation"], "commercial_ok")
    registry.set_capacity(
        "disabled", remaining=0, limit_value=10, reset_at=expired, health="disabled"
    )
    assert all(row["id"] != "disabled" for row in registry.available("text_generation"))
    assert registry.get("disabled")["health"] == "disabled"


def test_openrouter_reset_header_is_unix_epoch_milliseconds():
    epoch_ms = (datetime.now(timezone.utc) + timedelta(hours=1)).timestamp() * 1000
    parsed = datetime.fromisoformat(
        reset_at_from_headers({"x-ratelimit-reset": str(int(epoch_ms))})
    )
    assert parsed > datetime.now(timezone.utc) + timedelta(minutes=59)
    assert parsed < datetime.now(timezone.utc) + timedelta(hours=1, minutes=1)


def test_groq_reset_header_remains_a_relative_duration():
    parsed = datetime.fromisoformat(
        reset_at_from_headers({"x-ratelimit-reset-requests": "90s"})
    )
    assert parsed > datetime.now(timezone.utc) + timedelta(seconds=89)
    assert parsed < datetime.now(timezone.utc) + timedelta(seconds=91)
