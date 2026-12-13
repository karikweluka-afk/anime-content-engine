import json
from app.analytics.store import AnalyticsStore
from app.database.database import connect, initialize


def _publish(content_id, video_id):
    with connect() as conn:
        conn.execute(
            """INSERT INTO content_items
            (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,datetime('now'))""",
            (content_id,"episode_summary",content_id,"published",50,0,"{}", "2026-12-01T00:00:00+00:00"),
        )
        conn.execute(
            """INSERT INTO publications
            (id,content_item_id,platform,external_id,status,published_at,metadata_json,created_at)
            VALUES(?,?,?,?,?,?,?,datetime('now'))""",
            (f"pub-{content_id}",content_id,"youtube",video_id,"published",
             "2026-12-01T00:00:00+00:00",json.dumps({"channel_id":"chan"})),
        )


def test_detail_rotation_includes_low_and_zero_view_published_videos(tmp_path, monkeypatch):
    from app.database import database
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "analytics.sqlite3")
    initialize()
    store = AnalyticsStore()
    _publish("item-top", "video-top")
    _publish("item-low", "video-low")
    _publish("item-zero", "video-zero")
    store.upsert_rows("chan", [
        {"video":"video-top","day":"2026-12-10","views":10000},
        {"video":"video-low","day":"2026-12-10","views":1},
    ])
    store.record_retention_run("chan", "video-top", "success")
    candidates = store.videos_due_for_detail("chan", limit=10)
    ids = {row["video_id"] for row in candidates}
    assert "video-top" not in ids
    assert {"video-low", "video-zero"} <= ids
