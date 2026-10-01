from app.providers.manager import ProviderManager


def test_provider_manager_loads_without_credentials(tmp_path, monkeypatch):
    config = tmp_path / "providers.yaml"
    config.write_text("""
providers:
  - id: groq
    kind: llm
    adapter: groq
    capabilities: [text_generation]
    license_status: commercial_ok
    enabled: true
    metadata:
      api_key_env: TEST_MISSING_KEY
      base_url: https://example.invalid
      model: test
""")
    monkeypatch.delenv("TEST_MISSING_KEY", raising=False)
    manager = ProviderManager(config)
    router = manager.load()
    assert manager.registry.get("groq") is not None
    assert "groq" not in router.adapters


def test_registry_capability_matching_is_exact(tmp_path, monkeypatch):
    from app.database import database
    from app.providers.registry import ProviderRegistry
    db = tmp_path / "x.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    database.initialize(db)
    registry = ProviderRegistry()
    registry.register("a", "x", "mock", ["text_generation"], "commercial_ok")
    registry.set_capacity("a", remaining=1, health="healthy")
    assert registry.available("text_generation")
    assert not registry.available("generation")
