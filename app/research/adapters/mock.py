from datetime import datetime, timezone
from app.research.base import SourceAdapter
from app.research.models import ReleaseEvent


class MockReleaseAdapter(SourceAdapter):
    name = "mock"

    def __init__(self, events=None):
        self.events = events or []

    async def poll(self):
        return list(self.events)

    @staticmethod
    def sample():
        return ReleaseEvent(
            source="anime",
            external_id="demo-episode-1",
            medium="anime",
            series_id="demo-series",
            series_title="Demo Series",
            event_type="episode",
            number=1,
            title="Episode 1",
            url=None,
            published_at=datetime.now(timezone.utc),
        )
