import asyncio
from app.database.database import initialize
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.adapters.mock import MockProvider


def test_provider_pool_uses_available_capacity(tmp_path, monkeypatch):
    import app.database.database as database
    db = tmp_path / "providers.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    initialize(db)

    registry = ProviderRegistry()
    registry.register("a", "llm", "mock", ["text"], license_status="commercial_ok")
    registry.register("b", "llm", "mock", ["text"], license_status="commercial_ok")
    registry.set_capacity("a", remaining=0, health="healthy")
    registry.set_capacity("b", remaining=10, health="healthy")

    a = MockProvider("a", fail=True)
    b = MockProvider("b", outputs={"text": "from-b"})

    router = ResourceRouter(registry)
    router.attach("a", a)
    router.attach("b", b)

    provider_id, result = asyncio.run(router.execute("text", {"prompt": "x"}))
    assert provider_id == "b"
    assert result.output == "from-b"


def test_no_commercial_provider_is_not_silently_used(tmp_path, monkeypatch):
    import app.database.database as database
    db = tmp_path / "license.db"
    monkeypatch.setattr("app.database.database.DEFAULT_DB", db)
    initialize(db)

    registry = ProviderRegistry()
    registry.register("nc", "llm", "mock", ["text"], license_status="noncommercial")
    registry.set_capacity("nc", remaining=10, health="healthy")

    assert registry.available("text", commercial_only=True) == []
