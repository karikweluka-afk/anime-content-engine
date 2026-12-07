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


def test_paid_provider_requires_both_budget_and_license_approval(tmp_path, monkeypatch):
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
    assert manager.registry.get("paid-tts")["health"] == "unknown"
