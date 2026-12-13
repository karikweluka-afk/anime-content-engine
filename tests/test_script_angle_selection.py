import asyncio
import json
from datetime import datetime, timezone
from app.database.database import connect
from app.providers.base import ProviderResult
from app.research.models import ReleaseEvent
from app.research.release_store import ReleaseStore
from app.scripts.handler import generate_script


class PlainTextRouter:
    async def execute(self, capability, payload, commercial_only=True):
        self.prompt = payload["prompt"]
        narration = " ".join([
            "The battle changes everything for the rival warriors.",
            "The holy champion attacks while the undead fighter counters.",
            "Their powers collide and the cathedral begins to collapse.",
            "The fight exposes the weakness in the champion's sacred defence.",
            "Ruin survives the clash, but the Holy Order prepares a darker response.",
        ] * 2)
        return "local-test", ProviderResult(output=narration)


def test_script_generation_preserves_focused_angle_and_per_item_spoiler_level():
    event = ReleaseEvent(
        source="test", external_id="angle-1", medium="anime", series_id="dead-server",
        series_title="DEAD SERVER", event_type="new_episode", number=1,
        title="The Holy Champion attacks Ruin", url="https://example.test/dead-server/1",
        published_at=datetime.now(timezone.utc), metadata={},
    )
    _, event_id = ReleaseStore().insert(event)
    with connect() as conn:
        conn.execute(
            """INSERT INTO content_items
            (id,type,title,status,priority,source_event_id,spoiler_level,metadata_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,datetime('now'),datetime('now'))""",
            ("focused-fight", "big_moment", "Fight Breakdown", "planned", 95, event_id, 2,
             json.dumps({
                 "medium":"anime", "series_title":"DEAD SERVER", "content_angle":"fight",
                 "content_intelligence":{"primary_angle":"death","spoiler_level":3},
             })),
        )
    router = PlainTextRouter()
    result = asyncio.run(generate_script({"payload":{"content_id":"focused-fight"}}, router))
    assert result["angle"] == "fight"
    assert result["spoiler_level"] == 2
    assert "Angle: fight" in router.prompt
    assert "Spoiler level: 2" in router.prompt
