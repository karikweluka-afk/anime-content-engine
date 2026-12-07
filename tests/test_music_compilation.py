import asyncio
import json
from pathlib import Path
import uuid

import app.database.database as database
from app.database.database import connect, initialize
from app.providers.router import ResourceRouter
from app.production.longform import CompilationEngine, LongformEngine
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
    monkeypatch.setattr(LongformEngine, "validate", lambda self, path, min_seconds=30: {"ok": True, "errors": [], "duration_seconds": min_seconds})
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


def test_compilation_repeats_tracks_to_exact_30_minute_target(tmp_path, monkeypatch):
    import subprocess

    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    output = tmp_path / "mix.mp4"
    seen = {}

    def fake_probe(self, path):
        return 1800.0 if Path(path) == output else 180.0

    def fake_run(command, **kwargs):
        concat_path = Path(command[command.index("-i") + 1])
        seen["entries"] = concat_path.read_text(encoding="utf-8").count("file '")
        seen["target"] = command[command.index("-t") + 1]
        output.write_bytes(b"rendered mix")

    monkeypatch.setattr(CompilationEngine, "_probe", fake_probe)
    monkeypatch.setattr("app.production.longform.subprocess.run", fake_run)
    result = CompilationEngine().compile(output, [first, second], target_seconds=1800)

    assert Path(result).is_file()
    assert seen["target"] == "1800"
    assert seen["entries"] == 10
    assert not (tmp_path / "mix.concat.txt").exists()


def test_compilation_rejects_mix_duration_outside_30_to_60_minutes(tmp_path):
    source = tmp_path / "song.mp4"
    source.write_bytes(b"song")
    import pytest
    with pytest.raises(ValueError, match="between 1800 and 3600"):
        CompilationEngine().compile(tmp_path / "mix.mp4", [source], target_seconds=1200)
