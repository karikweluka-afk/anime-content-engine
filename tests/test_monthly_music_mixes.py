import asyncio
import json
import uuid
from pathlib import Path

import app.database.database as database
from app.database.database import connect, initialize
from app.providers.router import ResourceRouter
from app.production.longform import CompilationEngine, LongformEngine
from app.workflow.handlers import Workflow


class FakeAnalytics:
    def __init__(self):
        self.calls = []

    async def query_video_view_counts(self, video_ids):
        self.calls.append(list(video_ids))
        return [
            {"video": f"yt-{i}", "views": str(1000 - i * 10)}
            for i in range(11)
        ]


def test_monthly_mix_selects_only_top_viewed_published_tracks_in_requested_genre(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    initialize(db_path)
    source_paths = []
    now = "2026-12-01T00:00:00+00:00"
    with connect(db_path) as conn:
        for index in range(11):
            content_id = f"sad-{index}"
            video_path = tmp_path / f"{content_id}.mp4"
            video_path.write_bytes(b"valid-source-video")
            source_paths.append(video_path)
            metadata = json.dumps({"genre": "sad", "music": {"genre": "sad"}})
            conn.execute(
                """INSERT INTO content_items
                   (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (content_id, "music_longform", content_id, "published", 50, 0, metadata, now, now),
            )
            conn.execute(
                """INSERT INTO longform_videos
                   (id,content_id,video_path,duration_seconds,status,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), content_id, str(video_path), 180, "rendered", "{}", now, now),
            )
            conn.execute(
                """INSERT INTO publications
                   (id,content_item_id,platform,external_id,status,published_at,metadata_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (f"pub-{index}", content_id, "youtube", f"yt-{index}", "published", now, "{}", now),
            )

    monkeypatch.setattr("app.workflow.handlers.PROJECT_ROOT", tmp_path)
    def fake_compile(self, output_path, videos, *, target_seconds=None):
        Path(output_path).write_bytes(b"compiled-video")
        with connect() as conn:
            conn.execute(
                """INSERT INTO compilations
                   (id,title,output_path,duration_seconds,status,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                ("monthly-comp", "Sad mix", str(output_path), target_seconds, "rendered", "{}", now, now),
            )
        return str(output_path)

    monkeypatch.setattr(CompilationEngine, "compile", fake_compile)
    monkeypatch.setattr(LongformEngine, "validate", lambda self, path, min_seconds=30: {"ok": True, "errors": [], "duration_seconds": min_seconds})
    workflow = Workflow(ResourceRouter())
    workflow.analytics_client = FakeAnalytics()
    result = asyncio.run(workflow.compile_monthly_music_mix({
        "payload": {"genre": "sad", "channel_id": "channel-test",
                    "month": "2026-12", "target_seconds": 1800}
    }))
    # The next genre reuses the same published-video view snapshot.
    other_genre = asyncio.run(workflow.compile_monthly_music_mix({
        "payload": {"genre": "party", "channel_id": "channel-test",
                    "month": "2026-12", "target_seconds": 1800}
    }))
    assert other_genre["status"] == "skipped_insufficient_catalog"
    assert len(workflow.analytics_client.calls) == 1

    assert result["genre"] == "sad"
    assert result["selected_tracks"] == 10
    assert [item["content_id"] for item in result["selection"]] == [f"sad-{i}" for i in range(10)]
    assert Path(result["video_path"]).is_file()
    with connect() as conn:
        row = conn.execute(
            "SELECT metadata_json FROM content_items WHERE id=?",
            (result["content_id"],),
        ).fetchone()
    metadata = json.loads(row["metadata_json"])
    assert metadata["genre"] == "sad"
    assert metadata["mix_month"] == "2026-12"
    assert result["playlist_id"]
    assert result["playlist_status"] == "queued"
    with connect() as conn:
        playlist = conn.execute(
            "SELECT title,privacy_status,status,content_ids_json FROM youtube_playlists WHERE id=?",
            (result["playlist_id"],),
        ).fetchone()
        playlist_job = conn.execute(
            "SELECT idempotency_key FROM jobs WHERE type='create_youtube_playlist' AND idempotency_key=?",
            (f"monthly-youtube-playlist:{result['playlist_id']}",),
        ).fetchone()
    assert playlist["title"] == "Sad Music — Top Anime Music — 2026-12"
    assert playlist["privacy_status"] == "private"
    assert playlist["status"] == "queued"
    assert len(json.loads(playlist["content_ids_json"])) == 10
    assert playlist_job is not None


def test_monthly_mix_skips_when_genre_catalog_is_too_short(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    initialize(db_path)
    workflow = Workflow(ResourceRouter())
    workflow.analytics_client = FakeAnalytics()
    result = asyncio.run(workflow.compile_monthly_music_mix({
        "payload": {"genre": "party", "channel_id": "channel-test",
                    "month": "2026-12", "target_seconds": 1800}
    }))
    assert result["status"] == "skipped_insufficient_catalog"
    assert result["selected_tracks"] == 0
