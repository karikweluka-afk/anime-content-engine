from datetime import datetime, timezone
import json

from app.database.database import initialize
from app.research.models import ReleaseEvent
from app.research.store import EventStore
from app.content.planner import ContentPlanner


def test_event_dedupe_and_planning(tmp_path, monkeypatch):
    db = tmp_path / "research.db"
    import app.database.database as database
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    monkeypatch.setattr("app.research.store.connect", lambda: database.connect(db))
    monkeypatch.setattr("app.content.planner.connect", lambda: database.connect(db))

    initialize(db)

    event = ReleaseEvent(
        source="anime",
        external_id="ep1",
        medium="anime",
        series_id="one",
        series_title="One",
        event_type="episode",
        number=1,
        title="Episode 1",
        url="https://example.test/ep1",
        published_at=datetime.now(timezone.utc),
    )

    store = EventStore()
    assert store.insert(event) is True
    assert store.insert(event) is False

    planner = ContentPlanner(store)
    created = planner.plan_recent()
    assert len(created) == 1

    # Second planning pass must not duplicate the content item.
    assert planner.plan_recent() == []
