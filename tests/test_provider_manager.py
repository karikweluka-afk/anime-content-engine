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


def test_groq_provider_requires_explicit_free_tier_confirmation(tmp_path, monkeypatch):
    config = tmp_path / "providers.yaml"
    config.write_text(""" 
providers:
  - id: groq-free
    kind: llm
    adapter: groq
    capabilities: [text_generation]
    license_status: commercial_ok
    enabled: true
    metadata:
      api_key_env: TEST_GROQ_KEY
      cost_tier: free
      free_tier_confirmation_env: TEST_GROQ_FREE_CONFIRMED
      base_url: https://api.groq.com/openai/v1
      model: openai/gpt-oss-20b
""")
    monkeypatch.setenv("TEST_GROQ_KEY", "test-key")
    monkeypatch.delenv("TEST_GROQ_FREE_CONFIRMED", raising=False)
    manager = ProviderManager(config)
    router = manager.load()
    assert "groq-free" not in router.adapters
    assert manager.registry.get("groq-free")["health"] == "budget_disabled"

    monkeypatch.setenv("TEST_GROQ_FREE_CONFIRMED", "1")
    manager = ProviderManager(config)
    router = manager.load()
    assert "groq-free" in router.adapters
