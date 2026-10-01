import asyncio
from app.database.database import initialize
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.adapters.mock import MockProvider


def test_finite_capacity_is_consumed(tmp_path, monkeypatch):
    db = tmp_path / 'capacity.db'
    monkeypatch.setattr('app.database.database.DEFAULT_DB', db)
    initialize()
    registry = ProviderRegistry()
    registry.register('p', 'llm', 'mock', ['text'], license_status='commercial_ok')
    registry.set_capacity('p', remaining=2, health='healthy')
    router = ResourceRouter(registry)
    router.attach('p', MockProvider('p'))
    asyncio.run(router.execute('text', {}))
    assert registry.get('p')['remaining'] == 1
    asyncio.run(router.execute('text', {}))
    assert registry.get('p')['remaining'] == 0
    assert registry.available('text') == []
