import yaml
from app.database import database
from app.database.database import initialize
from app.providers.manager import ProviderManager
from app.providers.llm.openai_compatible import OpenAICompatibleAdapter


def test_optional_ollama_provider_is_loaded_only_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "providers.sqlite3")
    initialize()
    config = tmp_path / "providers.yaml"
    config.write_text(yaml.safe_dump({"providers": [{
        "id": "ollama-local", "kind": "llm", "adapter": "ollama",
        "capabilities": ["text_generation"], "license_status": "commercial_ok",
        "enabled": True, "enabled_env": "OLLAMA_ENABLED",
        "metadata": {
            "api_key_env": "OLLAMA_API_KEY",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "qwen2.5:1.5b", "cost_tier": "free_local",
        }, "capacity": {},
    }]}), encoding="utf-8")
    monkeypatch.setenv("OLLAMA_API_KEY", "ollama-local")
    monkeypatch.setenv("OLLAMA_ENABLED", "0")
    manager = ProviderManager(config_path=str(config))
    manager.load()
    assert "ollama-local" not in manager.router.adapters

    monkeypatch.setenv("OLLAMA_ENABLED", "1")
    manager = ProviderManager(config_path=str(config))
    manager.load()
    assert isinstance(manager.router.adapters["ollama-local"], OpenAICompatibleAdapter)
    assert manager.registry.get("ollama-local")["health"] == "unknown"
