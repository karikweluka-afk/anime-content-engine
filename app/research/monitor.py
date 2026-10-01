import logging
from app.research.base import SourceAdapter
from app.research.store import EventStore

log = logging.getLogger(__name__)


class ReleaseMonitor:
    def __init__(self, adapters=None, store=None):
        self.adapters: list[SourceAdapter] = adapters or []
        self.store = store or EventStore()

    def add(self, adapter: SourceAdapter):
        self.adapters.append(adapter)

    async def poll_once(self) -> dict:
        inserted = 0
        errors = []

        for adapter in self.adapters:
            try:
                events = await adapter.poll()
                for event in events:
                    inserted += int(self.store.insert(event))
            except Exception as exc:
                log.exception("Source adapter %s failed", adapter.name)
                errors.append({"source": adapter.name, "error": str(exc)})

        return {
            "adapters": len(self.adapters),
            "inserted": inserted,
            "errors": errors,
        }
