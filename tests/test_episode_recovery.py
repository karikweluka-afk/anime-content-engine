import json

from app.database import database
from app.animation.episode_store import recover_completed_episode


def test_recovery_uses_completed_production_manifest_after_worker_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    story_path = tmp_path / "story.json"
    monkeypatch.setenv("ANIMATION_STORY_BIBLE", str(story_path))
    database.initialize()

    video = tmp_path / "final.mp4"
    video.write_bytes(b"rendered-video")
    episode = {
        "title": "The Sacred Invoice",
        "continuity_update": {"open_threads": ["Who owns the relic?"]},
    }
    metadata = json.dumps({"episode": episode, "human_review_required": False})
    manifest = json.dumps({
        "content_id": "animated-comedy-00001",
        "state": "ready_to_publish",
        "video_path": str(video),
        "qa": {"ok": True, "errors": []},
    })
    with database.connect() as conn:
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,datetime('now'),datetime('now'))""",
            ("animated-comedy-00001", "animated_comedy_short", episode["title"], "planned", metadata),
        )
        conn.execute(
            "INSERT INTO production_manifests(content_id,manifest_json,updated_at) VALUES(?,?,datetime('now'))",
            ("animated-comedy-00001", manifest),
        )

    story = {"continuity": {"episode_number": 0, "open_threads": []}}
    recovered = recover_completed_episode("animated-comedy-00001", story, 1)

    assert recovered["recovered_existing"] is True
    assert recovered["status"] == "ready_to_publish"
    assert recovered["production"]["video_path"] == str(video)
    persisted_story = json.loads(story_path.read_text(encoding="utf-8"))
    assert persisted_story["continuity"]["episode_number"] == 1
    with database.connect() as conn:
        row = conn.execute(
            "SELECT status,metadata_json FROM content_items WHERE id=?",
            ("animated-comedy-00001",),
        ).fetchone()
    assert row["status"] == "ready_to_publish"
    assert json.loads(row["metadata_json"])["production"]["qa"]["ok"] is True
    assert json.loads(row["metadata_json"])["human_review_required"] is False
