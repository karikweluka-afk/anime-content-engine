from app.database.database import initialize, connect
import app.database.database as database
from app.youtube.publisher import PublicationStore


def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "engine.db"
    monkeypatch.setattr(database, "DEFAULT_DB", path)
    initialize(path)
    with connect(path) as conn:
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES ('content-1','short','Test','ready_to_publish',50,0,'{}','now','now')"""
        )
    return path


def test_publication_claim_is_exclusive_until_reconciled(tmp_path, monkeypatch):
    fresh_db(tmp_path, monkeypatch)
    store = PublicationStore()

    first = store.claim("content-1", "youtube")
    second = store.claim("content-1", "youtube")

    assert first["_claimed_new"] is True
    assert second["_claimed_new"] is False
    assert second["status"] == "publishing"


def test_failed_publication_can_be_reclaimed(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    store = PublicationStore()
    first = store.claim("content-1", "youtube")

    with connect(path) as conn:
        conn.execute(
            "UPDATE publications SET status='failed' WHERE id=?",
            (first["id"],),
        )

    retry = store.claim("content-1", "youtube")
    assert retry["_claimed_new"] is True
    assert retry["status"] == "publishing"
