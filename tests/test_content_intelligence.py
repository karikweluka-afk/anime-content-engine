import json
from datetime import datetime, timezone

from app.content.intelligence import ContentIntelligence
from app.content.planner import ContentPlanner
from app.database.database import connect
from app.research.collector import ResearchCollector
from app.research.models import ReleaseEvent
from app.research.release_store import ReleaseStore


def make_event(title="Chapter 101", event_type="new_chapter", medium="manga"):
    return ReleaseEvent(
        source="test", external_id="101", medium=medium, series_id="one-piece",
        series_title="One Piece", event_type=event_type, number=101,
        title=title, url="https://example.test/101",
        published_at=datetime.now(timezone.utc), metadata={}
    )


def test_revelation_beats_generic_recap_and_persists():
    _, event_id = ReleaseStore().insert(make_event("The true identity is finally revealed"))
    collector = ResearchCollector()
    sid = collector.store("article", "https://example.test/a", "Reveal", "The chapter reveals the true identity and confirms the secret origin.")
    with connect() as conn:
        conn.execute("INSERT INTO release_event_sources VALUES (?,?)", (event_id, sid))

    result = ContentIntelligence().analyze_and_persist(event_id)
    assert result["primary_angle"] == "revelation"
    assert result["spoiler_level"] == 3
    assert ContentIntelligence().get(event_id)["primary_angle"] == "revelation"


def test_fight_release_gets_big_moment():
    _, event_id = ReleaseStore().insert(make_event("A brutal battle begins"))
    sid = ResearchCollector().store("article", "https://example.test/b", "Fight", "The two rivals clash in an intense battle and one defeats the other.")
    with connect() as conn:
        conn.execute("INSERT INTO release_event_sources VALUES (?,?)", (event_id, sid))
    result = ContentIntelligence().analyze_and_persist(event_id)
    assert result["primary_angle"] == "fight"


def test_no_signal_falls_back_to_recap():
    _, event_id = ReleaseStore().insert(make_event("Chapter 101"))
    result = ContentIntelligence().analyze_and_persist(event_id)
    assert result["primary_angle"] == "recap"
    assert result["spoiler_level"] == 1


def test_word_matching_does_not_trigger_on_substrings():
    angles = ContentIntelligence().classify_text("The character is well formed and informed.")
    assert not any(a.kind == "fight" for a in angles)
    assert not any(a.kind == "death" for a in angles)


def test_planner_selects_big_moment_and_persists_intelligence():
    _, event_id = ReleaseStore().insert(make_event("A new transformation is revealed"))
    sid = ResearchCollector().store("article", "https://example.test/c", "Power", "The hero awakens a new power and transformation.")
    with connect() as conn:
        conn.execute("INSERT INTO release_event_sources VALUES (?,?)", (event_id, sid))
    created = ContentPlanner().plan_recent()
    assert len(created) == 2
    with connect() as conn:
        rows = conn.execute("SELECT type,title,spoiler_level,metadata_json FROM content_items WHERE source_event_id=? ORDER BY type", (event_id,)).fetchall()
        row = next(item for item in rows if item["type"] == "big_moment")
        intel = conn.execute("SELECT * FROM content_intelligence WHERE release_event_id=?", (event_id,)).fetchone()
    assert {item["type"] for item in rows} == {"chapter_summary", "big_moment"}
    assert row["title"].startswith("Power-Up Breakdown:")
    assert row["spoiler_level"] == 3
    assert json.loads(row["metadata_json"])["content_intelligence"]["primary_angle"] == "power_up"
    assert intel is not None
    # Replanning the same release is idempotent.
    assert ContentPlanner().plan_recent() == []

import asyncio
from app.workflow.handlers import Workflow


class DummyRouter:
    async def execute(self, *args, **kwargs):
        from app.providers.base import ProviderResult
        return "dummy", ProviderResult(output=[{"title": "Battle", "description": "The rivals clash in a battle.", "url": "https://example.test/research"}])


def test_research_stage_blocks_when_sources_lack_verified_facts():
    _, event_id = ReleaseStore().insert(make_event("Chapter 102"))
    planner = ContentPlanner()
    created = planner.plan_recent()
    # The event was planned from its release source before research evidence existed.
    assert created
    content_id = created[0]
    asyncio.run(Workflow(DummyRouter()).research_release({"payload": {"content_id": content_id}}))
    with connect() as conn:
        row = conn.execute("SELECT status,metadata_json,spoiler_level FROM content_items WHERE id=?", (content_id,)).fetchone()
    meta = json.loads(row["metadata_json"])
    assert row["status"] == "research_blocked"
    assert meta["research_status"] == "insufficient_evidence"
    assert meta["research_result"]["facts_extracted"] < 3
    with connect() as conn:
        queued_scripts = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE type='generate_script'"
        ).fetchone()["n"]
    assert queued_scripts == 0


def test_planner_emits_two_focused_shorts_when_two_angles_have_strong_evidence():
    _, event_id = ReleaseStore().insert(make_event("A brutal battle ends in a shocking death"))
    sid = ResearchCollector().store(
        "article", "https://example.test/multi", "Battle and death",
        "The rivals clash in a brutal battle. One fighter is killed and dies after the final attack.",
    )
    with connect() as conn:
        conn.execute("INSERT INTO release_event_sources VALUES (?,?)", (event_id, sid))
    created = ContentPlanner().plan_recent()
    assert len(created) == 3
    with connect() as conn:
        rows = conn.execute(
            "SELECT type,metadata_json FROM content_items WHERE source_event_id=?",
            (event_id,),
        ).fetchall()
    focused = {
        json.loads(row["metadata_json"])["content_angle"]
        for row in rows if row["type"] == "big_moment"
    }
    assert focused == {"death", "fight"}
    assert ContentPlanner().plan_recent() == []
