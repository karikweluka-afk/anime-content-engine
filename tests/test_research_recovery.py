import json
from datetime import datetime, timezone

from app.database.database import connect
from app.workflow.handlers import Workflow


def _seed_blocked_item(item_id, event_id, metadata):
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO release_events
               (id,dedupe_key,medium,series_id,series_title,event_type,number,title,published_at,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (event_id, f"dedupe-{event_id}", "manga", "series-1", "Series 1", "chapter",
             1, "Chapter 1", now, "{}", now),
        )
        conn.execute(
            """INSERT INTO sources (id,source_type,url,title,published_at,checksum,raw_text,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("source-1", "official", "https://example.com/chapter", "Chapter source", now,
             "checksum-new", "A verified source excerpt.", "{}", now),
        )
        conn.execute(
            "INSERT INTO release_event_sources (release_event_id,source_id) VALUES(?,?)",
            (event_id, "source-1"),
        )
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,source_event_id,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (item_id, "short", "Chapter 1", "research_blocked", 50, 0, event_id,
             json.dumps(metadata), now, now),
        )


def test_plan_content_requeues_blocked_items_when_provider_becomes_available(monkeypatch):
    from app import workflow as workflow_package
    import app.workflow.handlers as handlers

    _seed_blocked_item(
        "blocked-1", "event-1",
        {"research_provider_ids": [], "research_source_signature": ["source-1:checksum-new"]},
    )

    class FakePlanner:
        def plan_recent(self, limit):
            return []

    class Registry:
        def available(self, capability, commercial_only=True):
            assert capability == "text_generation"
            return [{"id": "groq-gpt-oss-20b"}]

    workflow = Workflow.__new__(Workflow)
    workflow.router = type("Router", (), {"registry": Registry()})()
    monkeypatch.setattr(handlers, "ContentPlanner", FakePlanner)

    workflow_result = __import__("asyncio").run(
        workflow.plan_content({"payload": {"limit": 20}})
    )
    assert workflow_result == []
    with connect() as conn:
        jobs = conn.execute(
            "SELECT type,payload_json,idempotency_key FROM jobs WHERE type='research_release'"
        ).fetchall()
    assert len(jobs) == 1
    assert json.loads(jobs[0]["payload_json"])["content_id"] == "blocked-1"
    assert jobs[0]["idempotency_key"].startswith("research-retry:blocked-1:")


def test_plan_content_does_not_loop_retry_without_changed_inputs(monkeypatch):
    import app.workflow.handlers as handlers

    _seed_blocked_item(
        "blocked-2", "event-2",
        {"research_provider_ids": [], "research_source_signature": ["source-1:checksum-new"]},
    )

    class FakePlanner:
        def plan_recent(self, limit):
            return []

    class Registry:
        def available(self, capability, commercial_only=True):
            return []

    workflow = Workflow.__new__(Workflow)
    workflow.router = type("Router", (), {"registry": Registry()})()
    monkeypatch.setattr(handlers, "ContentPlanner", FakePlanner)

    __import__("asyncio").run(workflow.plan_content({"payload": {"limit": 20}}))
    with connect() as conn:
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE type='research_release'"
        ).fetchone()["n"]
    assert count == 0


def test_plan_content_requeues_script_blocked_items_when_provider_recovers(monkeypatch):
    import app.workflow.handlers as handlers

    _seed_blocked_item(
        "script-blocked-1", "script-event-1",
        {"script_provider_ids": [], "script_source_signature": ["source-1:checksum-new"]},
    )
    with connect() as conn:
        conn.execute("UPDATE content_items SET status='script_blocked' WHERE id='script-blocked-1'")

    class FakePlanner:
        def plan_recent(self, limit):
            return []

    class Registry:
        def available(self, capability, commercial_only=True):
            return [{"id": "openrouter-gemma4-free"}]

    workflow = Workflow.__new__(Workflow)
    workflow.router = type("Router", (), {"registry": Registry()})()
    monkeypatch.setattr(handlers, "ContentPlanner", FakePlanner)

    import asyncio
    asyncio.run(workflow.plan_content({"payload": {"limit": 20}}))
    with connect() as conn:
        jobs = conn.execute(
            "SELECT type,payload_json FROM jobs WHERE type='research_release'"
        ).fetchall()
    assert len(jobs) == 1
    assert json.loads(jobs[0]["payload_json"])["content_id"] == "script-blocked-1"


def test_generate_script_persists_blocked_state_for_later_recovery(monkeypatch):
    import asyncio
    import app.workflow.handlers as handlers

    _seed_blocked_item("script-failure", "script-failure-event", {})
    with connect() as conn:
        conn.execute("UPDATE content_items SET status='researched' WHERE id='script-failure'")

    class FakePlanner:
        pass

    class Registry:
        def available(self, capability, commercial_only=True):
            return []

    class FailingScriptEngine:
        def __init__(self, router):
            pass
        async def generate(self, item):
            raise RuntimeError("model output failed evidence QA")

    workflow = Workflow.__new__(Workflow)
    workflow.router = type("Router", (), {"registry": Registry()})()
    monkeypatch.setattr(handlers, "ScriptEngine", FailingScriptEngine)

    try:
        asyncio.run(workflow.generate_script({"payload": {"content_id": "script-failure"}}))
    except RuntimeError as exc:
        assert "evidence QA" in str(exc)
    else:
        raise AssertionError("script failure was not propagated")

    with connect() as conn:
        row = conn.execute(
            "SELECT status,metadata_json FROM content_items WHERE id='script-failure'"
        ).fetchone()
    meta = json.loads(row["metadata_json"])
    assert row["status"] == "script_blocked"
    assert meta["script_status"] == "blocked"
    assert meta["script_error"] == "model output failed evidence QA"
    assert meta["script_provider_ids"] == []
