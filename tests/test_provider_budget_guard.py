from pathlib import Path

import app.database.database as database
from app.database.database import initialize
from app.providers.manager import ProviderManager


def test_paid_provider_is_not_attached_without_explicit_budget_opt_in(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    config = tmp_path / "providers.yaml"
    config.write_text(
        """providers:
  - id: paid-tts
    kind: tts
    adapter: espeak
    capabilities: [speech_synthesis]
    license_status: commercial_ok
    enabled: true
    metadata:
      cost_tier: paid
    capacity: {}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALLOW_PAID_PROVIDERS", "0")

    manager = ProviderManager(config_path=str(config))
    manager.load()

    provider = manager.registry.get("paid-tts")
    assert provider["health"] == "budget_disabled"
    assert manager.registry.available("speech_synthesis") == []


def test_paid_provider_stays_disabled_even_when_legacy_opt_in_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    config = tmp_path / "providers.yaml"
    config.write_text(
        """providers:
  - id: paid-tts
    kind: tts
    adapter: espeak
    capabilities: [speech_synthesis]
    license_status: requires_review
    enabled: true
    metadata:
      cost_tier: paid
    capacity: {}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALLOW_PAID_PROVIDERS", "1")

    manager = ProviderManager(config_path=str(config))
    manager.load()

    assert manager.registry.available("speech_synthesis", commercial_only=True) == []
    assert manager.registry.get("paid-tts")["health"] == "budget_disabled"


def test_provider_with_unknown_cost_tier_is_not_assumed_free(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    config = tmp_path / "providers.yaml"
    config.write_text("""providers:
  - id: unknown-cost
    kind: tts
    adapter: espeak
    capabilities: [speech_synthesis]
    license_status: commercial_ok
    enabled: true
    metadata: {}
    capacity: {}
""", encoding="utf-8")
    manager = ProviderManager(config_path=str(config))
    manager.load()
    assert "unknown-cost" not in manager.router.adapters
    assert manager.registry.get("unknown-cost")["health"] == "budget_disabled"


def test_remote_free_provider_daily_request_cap_is_enforced(tmp_path, monkeypatch):
    from app.providers.registry import ProviderRegistry
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    monkeypatch.setenv("FREE_PROVIDER_DAILY_REQUEST_LIMIT", "2")
    registry = ProviderRegistry()
    registry.register(
        "remote-free", "llm", "mock", ["text_generation"], "commercial_ok",
        metadata={"cost_tier": "free", "free_tier_confirmation_env": "CONFIRMED"},
    )
    registry.set_capacity("remote-free", health="healthy")
    assert registry.reserve("remote-free", 1, capability="text_generation")
    assert registry.reserve("remote-free", 1, capability="text_generation")
    assert registry.reserve("remote-free", 1, capability="text_generation") is False




def test_refunded_remote_request_does_not_consume_daily_quota(tmp_path, monkeypatch):
    from app.providers.registry import ProviderRegistry
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    monkeypatch.setenv("FREE_PROVIDER_DAILY_REQUEST_LIMIT", "1")
    registry = ProviderRegistry()
    registry.register(
        "remote-free", "llm", "mock", ["text_generation"], "commercial_ok",
        metadata={"cost_tier": "free", "free_tier_confirmation_env": "CONFIRMED"},
    )
    registry.set_capacity("remote-free", health="healthy")
    reservation = registry.reserve("remote-free", 1, capability="text_generation")
    assert reservation
    registry.finalize_usage(reservation, actual=0, success=False, error="provider rejected before consumption")
    retry = registry.reserve("remote-free", 1, capability="text_generation")
    assert retry

def test_paid_adapter_cannot_be_misclassified_as_free_local(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    initialize()
    monkeypatch.setenv("ELEVENLABS_API_KEY", "not-a-real-key")
    config = tmp_path / "providers.yaml"
    config.write_text("""providers:
  - id: fake-free-tts
    kind: tts
    adapter: elevenlabs
    capabilities: [speech_synthesis]
    license_status: commercial_ok
    enabled: true
    metadata:
      api_key_env: ELEVENLABS_API_KEY
      cost_tier: free_local
    capacity: {}
""", encoding="utf-8")
    manager = ProviderManager(config_path=str(config))
    manager.load()
    assert "fake-free-tts" not in manager.router.adapters
    assert manager.registry.get("fake-free-tts")["health"] == "budget_disabled"
