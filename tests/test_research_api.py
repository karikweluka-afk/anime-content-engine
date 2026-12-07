import json

import pytest
from fastapi.testclient import TestClient

from app.database.database import connect
from app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ACE_API_KEY', 'test-key')
    with TestClient(app) as test_client:
        yield test_client


def auth():
    return {"X-API-Key": "test-key"}


def test_research_blocked_items_can_be_inspected_and_retried(client):
    with connect() as conn:
        conn.execute(
            """INSERT INTO release_events
               (id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))""",
            ("research-event", "m:series:chapter:9", "manga", "series", "Example Series",
             "chapter", 9, "Chapter 9", "{}"),
        )
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,source_event_id,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("blocked-short", "short", "Example chapter summary", "research_blocked", 60, 0,
             "research-event",
             json.dumps({"research_status": "insufficient_evidence",
                         "research_result": {"facts_extracted": 1, "status": "insufficient_evidence"}}),
             "now", "now"),
        )

    blocked = client.get("/research/blocked", headers=auth())
    assert blocked.status_code == 200
    assert blocked.json()["blocked"][0]["id"] == "blocked-short"

    retry = client.post("/research/blocked-short/retry", headers=auth())
    assert retry.status_code == 202
    assert retry.json()["attempt"] == 1

    with connect() as conn:
        item = conn.execute(
            "SELECT status,metadata_json FROM content_items WHERE id='blocked-short'"
        ).fetchone()
        job = conn.execute(
            "SELECT type,status FROM jobs WHERE id=?",
            (retry.json()["job_id"],),
        ).fetchone()
    assert item["status"] == "researching"
    assert json.loads(item["metadata_json"])["research_attempts"] == 1
    assert job["type"] == "research_release"
    assert job["status"] == "pending"

    duplicate = client.post("/research/blocked-short/retry", headers=auth())
    assert duplicate.status_code == 409
