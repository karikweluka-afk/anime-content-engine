import pytest
from fastapi.testclient import TestClient

import app.database.database as database
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    monkeypatch.setenv("ACE_API_KEY", "test-key")
    monkeypatch.setenv("MUSIC_ENABLED", "1")
    with TestClient(app) as test_client:
        yield test_client


def auth():
    return {"X-API-Key": "test-key"}


def test_music_api_requires_authentication(client):
    response = client.get("/music/characters")
    assert response.status_code == 401


def test_character_profile_can_be_created_and_listed(client):
    payload = {
        "character": "Test Character",
        "anime": "Test Series",
        "personality": "Quiet, strategic and determined",
        "story": "A fictional character created for the API test",
        "emotional_state": "Resilient",
        "aesthetic": "Dark cinematic atmosphere",
    }
    created = client.post("/music/characters", json=payload, headers=auth())
    assert created.status_code == 201
    assert created.json()["ok"] is True

    listed = client.get("/music/characters", headers=auth())
    assert listed.status_code == 200
    assert listed.json()["characters"][0]["character"] == "Test Character"


def test_music_plan_requires_at_least_one_character(client):
    response = client.post("/music/plan?limit=2", headers=auth())
    assert response.status_code == 409


def test_music_plan_enqueues_job_after_profile_exists(client):
    payload = {
        "character": "Test Character",
        "anime": "Test Series",
        "personality": "Quiet, strategic and determined",
        "story": "A fictional character created for the API test",
    }
    client.post("/music/characters", json=payload, headers=auth())
    response = client.post("/music/plan?limit=2", headers=auth())
    assert response.status_code == 202
    assert response.json()["job_id"]



def test_music_release_and_compilation_lists_are_available(client):
    releases = client.get("/music/releases", headers=auth())
    compilations = client.get("/music/compilations", headers=auth())
    assert releases.status_code == 200
    assert releases.json()["releases"] == []
    assert compilations.status_code == 200
    assert compilations.json()["compilations"] == []



def test_music_generation_is_disabled_without_explicit_enablement(client, monkeypatch):
    monkeypatch.setenv("MUSIC_ENABLED", "0")
    response = client.post("/music/plan?limit=1", headers=auth())
    assert response.status_code == 409
    assert "disabled" in response.json()["detail"]


def _seed_published_release(content_id, video_id):
    from datetime import datetime, timezone
    from app.database.database import connect
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (content_id, "music_longform", content_id, "published", 50, 0, "{}", now, now),
        )
        conn.execute(
            """INSERT INTO publications
               (id,content_item_id,platform,external_id,status,published_at,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (f"pub-{content_id}", content_id, "youtube", video_id, "published", now, "{}", now),
        )


def test_youtube_playlist_requires_all_releases_to_be_published(client):
    response = client.post(
        "/music/playlists",
        json={"content_ids": ["not-published"], "title": "Test Mix"},
        headers=auth(),
    )
    assert response.status_code == 409
    assert "already be published" in response.json()["detail"]["message"]


def test_youtube_playlist_enqueues_only_published_releases(client):
    _seed_published_release("music-a", "video-a")
    _seed_published_release("music-b", "video-b")
    response = client.post(
        "/music/playlists",
        json={
            "content_ids": ["music-a", "music-b"],
            "title": "Anime Villain Themes",
            "description": "Original tracks",
            "privacy_status": "unlisted",
        },
        headers=auth(),
    )
    assert response.status_code == 202
    assert response.json()["item_count"] == 2
    assert response.json()["job_id"]
    listed = client.get("/music/playlists", headers=auth())
    assert listed.status_code == 200
    assert listed.json()["playlists"][0]["title"] == "Anime Villain Themes"


def test_youtube_playlist_reconciliation_resumes_unknown_creation(client):
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("playlist-local", "Test Mix", "", "private", "creation_unknown",
             json.dumps(["music-a"]), now, now),
        )
    response = client.post(
        "/music/playlists/playlist-local/reconcile",
        json={"youtube_playlist_id": "PLabcdef12345"},
        headers=auth(),
    )
    assert response.status_code == 202
    assert response.json()["youtube_playlist_id"] == "PLabcdef12345"
    with connect() as conn:
        row = conn.execute(
            "SELECT youtube_playlist_id,status FROM youtube_playlists WHERE id='playlist-local'"
        ).fetchone()
    assert row["youtube_playlist_id"] == "PLabcdef12345"
    assert row["status"] == "adding_items"

def test_playlist_creation_and_job_enqueue_are_atomic(client, monkeypatch):
    from app.database.database import connect
    from app.queue.queue import JobQueue
    _seed_published_release("music-atomic", "video-atomic")

    def fail_enqueue(self, conn, *args, **kwargs):
        raise RuntimeError("simulated queue write failure")

    monkeypatch.setattr(JobQueue, "enqueue_conn", fail_enqueue)
    with pytest.raises(RuntimeError, match="simulated queue write failure"):
        client.post(
            "/music/playlists",
            json={"content_ids": ["music-atomic"], "title": "Atomic Mix"},
            headers=auth(),
        )

    with connect() as conn:
        row = conn.execute("SELECT id FROM youtube_playlists WHERE title='Atomic Mix'").fetchone()
    assert row is None


def test_playlist_retry_endpoint_only_retries_failed_or_partial(client):
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("retry-playlist", "Retry Mix", "", "private", "partial", json.dumps(["music-a"]), now, now),
        )
    response = client.post("/music/playlists/retry-playlist/retry", headers=auth())
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    again = client.post("/music/playlists/retry-playlist/retry", headers=auth())
    assert again.status_code == 409


def test_playlist_reconcile_and_enqueue_are_atomic(client, monkeypatch):
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    from app.queue.queue import JobQueue
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("atomic-reconcile", "Atomic Mix", "", "private", "creation_unknown", json.dumps([]), now, now),
        )

    def fail_enqueue(self, conn, *args, **kwargs):
        raise RuntimeError("simulated queue write failure")

    monkeypatch.setattr(JobQueue, "enqueue_conn", fail_enqueue)
    with pytest.raises(RuntimeError, match="simulated queue write failure"):
        client.post(
            "/music/playlists/atomic-reconcile/reconcile",
            json={"youtube_playlist_id": "PLabcdef12345"},
            headers=auth(),
        )

    with connect() as conn:
        row = conn.execute(
            "SELECT youtube_playlist_id,status FROM youtube_playlists WHERE id='atomic-reconcile'"
        ).fetchone()
    assert row["youtube_playlist_id"] is None
    assert row["status"] == "creation_unknown"

def test_playlist_reconcile_rejects_creation_still_in_progress(client):
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("active-create", "Active Mix", "", "private", "creating", json.dumps([]), now, now),
        )
    response = client.post(
        "/music/playlists/active-create/reconcile",
        json={"youtube_playlist_id": "PLabcdef12345"},
        headers=auth(),
    )
    assert response.status_code == 409
    with connect() as conn:
        row = conn.execute(
            "SELECT youtube_playlist_id,status FROM youtube_playlists WHERE id='active-create'"
        ).fetchone()
    assert row["youtube_playlist_id"] is None
    assert row["status"] == "creating"


def test_playlist_owner_can_confirm_uncertain_creation_absent(client):
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("confirm-absent", "Absent Mix", "", "private", "creation_unknown", json.dumps([]), now, now),
        )
    denied = client.post(
        "/music/playlists/confirm-absent/confirm-not-created",
        json={"confirmed": False},
        headers=auth(),
    )
    assert denied.status_code == 422
    confirmed = client.post(
        "/music/playlists/confirm-absent/confirm-not-created",
        json={"confirmed": True},
        headers=auth(),
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["can_retry"] is True
    with connect() as conn:
        status = conn.execute(
            "SELECT status FROM youtube_playlists WHERE id='confirm-absent'"
        ).fetchone()["status"]
    assert status == "failed"
