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



def test_ambiguous_provider_error_keeps_reserved_quota_consumed(tmp_path, monkeypatch):
    import app.database.database as database
    from app.providers.base import ProviderError

    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "ambiguous-outcome.db")
    initialize()
    registry = ProviderRegistry()
    registry.register("uncertain", "llm", "mock", ["text"], license_status="commercial_ok")
    registry.set_capacity("uncertain", remaining=5, health="healthy")

    class AmbiguousProvider:
        async def execute(self, capability, payload):
            raise RuntimeError("connection dropped after request submission")

    router = ResourceRouter(registry)
    router.attach("uncertain", AmbiguousProvider())
    try:
        asyncio.run(router.execute("text", {"prompt": "x", "_resource_units": 2}))
    except ProviderError:
        pass
    else:
        raise AssertionError("provider failure should be propagated")

    provider = registry.get("uncertain")
    assert provider["remaining"] == 3
    from app.database.database import connect
    with connect() as conn:
        usage = conn.execute(
            "SELECT units,reserved,success,error FROM provider_usage WHERE provider_id='uncertain'"
        ).fetchone()
    assert usage["units"] == 2
    assert usage["reserved"] == 2
    assert usage["success"] == 0
    assert "unknown provider outcome" in usage["error"]


def test_missing_provider_usage_does_not_refund_reservation(tmp_path, monkeypatch):
    import app.database.database as database
    from app.providers.base import ProviderResult

    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "missing-usage.db")
    initialize()
    registry = ProviderRegistry()
    registry.register("no-telemetry", "llm", "mock", ["text"], license_status="commercial_ok")
    registry.set_capacity("no-telemetry", remaining=4, health="healthy")

    class NoUsageProvider:
        async def execute(self, capability, payload):
            return ProviderResult(output="ok", usage=0)

    router = ResourceRouter(registry)
    router.attach("no-telemetry", NoUsageProvider())
    asyncio.run(router.execute("text", {"prompt": "x", "_resource_units": 1}))
    assert registry.get("no-telemetry")["remaining"] == 3
