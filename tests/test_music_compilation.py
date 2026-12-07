import asyncio
import json
from pathlib import Path
import uuid

import app.database.database as database
from app.database.database import connect, initialize
from app.providers.router import ResourceRouter
from app.production.longform import CompilationEngine
from app.workflow.handlers import Workflow


def test_music_compilation_creates_reviewable_release(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    initialize(db_path)

    source_paths = []
    with connect(db_path) as conn:
        for index in range(2):
            content_id = f"song-{index}"
            video_path = tmp_path / f"{content_id}.mp4"
            video_path.write_bytes(b"source-video")
            source_paths.append(video_path)
            conn.execute(
                """INSERT INTO content_items
                   (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (content_id, "music_longform", f"Song {index}", "ready_to_publish",
                 70, 0, "{}", "now", "now"),
            )
            conn.execute(
                """INSERT INTO longform_videos
                   (id,content_id,video_path,duration_seconds,status,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), content_id, str(video_path), 180, "rendered", "{}", "now", "now"),
            )

    def fake_compile(self, output_path, videos, *, target_seconds=None):
        Path(output_path).write_bytes(b"compiled-video")
        with connect() as conn:
            conn.execute(
                """INSERT INTO compilations
                   (id,title,output_path,duration_seconds,status,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                ("comp-1", "Test Mix", str(output_path), target_seconds or 360, "rendered", "{}", "now", "now"),
            )
        return str(output_path)

    monkeypatch.setattr(CompilationEngine, "compile", fake_compile)
    workflow = Workflow(ResourceRouter())
    result = asyncio.run(workflow.compile_music({
        "payload": {
            "content_ids": ["song-0", "song-1"],
            "title": "Test Mix",
            "description": "A compilation of original music.",
        }
    }))

    assert Path(result["video_path"]).read_bytes() == b"compiled-video"
    with connect() as conn:
        item = conn.execute(
            "SELECT type,status,metadata_json FROM content_items WHERE id=?",
            (result["content_id"],),
        ).fetchone()
        count = conn.execute("SELECT COUNT(*) AS n FROM compilations").fetchone()["n"]

    metadata = json.loads(item["metadata_json"])
    assert item["type"] == "music_compilation"
    assert item["status"] == "ready_to_publish"
    assert metadata["human_review_required"] is True
    assert metadata["source_content_ids"] == ["song-0", "song-1"]
    assert count == 1

    repeated = asyncio.run(workflow.compile_music({
        "payload": {
            "content_ids": ["song-0", "song-1"],
            "title": "Test Mix",
        }
    }))
    assert repeated["existing"] is True



def test_music_generation_handlers_are_noop_when_disabled(monkeypatch):
    monkeypatch.delenv("MUSIC_ENABLED", raising=False)
    workflow = Workflow(ResourceRouter())
    plan = asyncio.run(workflow.plan_music({"payload": {"limit": 2}}))
    produce = asyncio.run(workflow.produce_music({"payload": {"content_id": "not-created"}}))
    assert plan["status"] == "disabled"
    assert produce["status"] == "disabled"
