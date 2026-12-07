import pytest

from app.youtube.uploader import YouTubeResumableUploader


class FakeResponse:
    def __init__(self, data=None, status_code=200, text=""):
        self._data = data or {}
        self.status_code = status_code
        self.text = text

    def json(self):
        return self._data


@pytest.mark.asyncio
async def test_add_video_to_playlist_is_idempotent_when_video_exists(monkeypatch):
    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())
    async def existing(_playlist_id):
        return {"video-1"}
    async def unexpected(*args, **kwargs):
        raise AssertionError("must not POST a duplicate playlist item")
    monkeypatch.setattr(uploader, "list_playlist_video_ids", existing)
    monkeypatch.setattr(uploader, "_playlist_request", unexpected)

    result = await uploader.add_video_to_playlist("playlist-1", "video-1", 0)
    assert result == {"video_id": "video-1", "already_present": True}


@pytest.mark.asyncio
async def test_add_video_to_playlist_posts_expected_resource(monkeypatch):
    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())
    seen = {}
    async def existing(_playlist_id):
        return set()
    async def request(method, url, **kwargs):
        seen.update({"method": method, "url": url, **kwargs})
        return FakeResponse({"id": "playlist-item-1"})
    monkeypatch.setattr(uploader, "list_playlist_video_ids", existing)
    monkeypatch.setattr(uploader, "_playlist_request", request)

    result = await uploader.add_video_to_playlist("playlist-1", "video-1", 3)
    assert result["id"] == "playlist-item-1"
    assert seen["method"] == "POST"
    assert seen["params"] == {"part": "snippet"}
    assert seen["json"]["snippet"]["playlistId"] == "playlist-1"
    assert seen["json"]["snippet"]["position"] == 3
    assert seen["json"]["snippet"]["resourceId"] == {
        "kind": "youtube#video", "videoId": "video-1"
    }


@pytest.mark.asyncio
async def test_create_playlist_persists_youtube_id(monkeypatch):
    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())
    seen = {}
    async def request(method, url, **kwargs):
        seen.update({"method": method, "url": url, **kwargs})
        return FakeResponse({"id": "PL123"})
    monkeypatch.setattr(uploader, "_playlist_request", request)

    result = await uploader.create_playlist("Mix", "Description", "unlisted")
    assert result == "PL123"
    assert seen["method"] == "POST"
    assert seen["params"] == {"part": "snippet,status"}
    assert seen["json"]["snippet"]["title"] == "Mix"
    assert seen["json"]["status"]["privacyStatus"] == "unlisted"


@pytest.mark.asyncio
async def test_workflow_persists_playlist_and_item_progress():
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    from app.workflow.handlers import Workflow

    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        for content_id, video_id in (("music-a", "video-a"), ("music-b", "video-b")):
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
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("playlist-local", "Test Mix", "Description", "unlisted", "queued",
             json.dumps(["music-a", "music-b"]), now, now),
        )

    class Publisher:
        def __init__(self):
            self.created = 0
            self.added = []
        async def create_playlist(self, title, description, privacy):
            self.created += 1
            assert (title, description, privacy) == ("Test Mix", "Description", "unlisted")
            return "PL-test-12345"
        async def add_video_to_playlist(self, playlist_id, video_id, position):
            self.added.append((playlist_id, video_id, position))

    publisher = Publisher()
    workflow = Workflow.__new__(Workflow)
    workflow.publisher = publisher
    job = {"payload": {"playlist_id": "playlist-local"}}

    first = await workflow.create_youtube_playlist(job)
    second = await workflow.create_youtube_playlist(job)

    assert first["status"] == "published"
    assert second["status"] == "published"
    assert publisher.created == 1
    assert publisher.added == [
        ("PL-test-12345", "video-a", 0),
        ("PL-test-12345", "video-b", 1),
    ]
    with connect() as conn:
        playlist = conn.execute(
            "SELECT youtube_playlist_id,status FROM youtube_playlists WHERE id='playlist-local'"
        ).fetchone()
        items = conn.execute(
            "SELECT content_item_id,position,status FROM youtube_playlist_items WHERE playlist_id='playlist-local' ORDER BY position"
        ).fetchall()
    assert playlist["youtube_playlist_id"] == "PL-test-12345"
    assert playlist["status"] == "published"
    assert [(row["content_item_id"], row["position"], row["status"]) for row in items] == [
        ("music-a", 0, "added"), ("music-b", 1, "added")
    ]

@pytest.mark.asyncio
async def test_playlist_creation_transport_error_is_marked_unknown(monkeypatch):
    import httpx
    from app.youtube.uploader import PlaylistMutationOutcomeUnknown

    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())

    async def fail(*args, **kwargs):
        raise httpx.ConnectError("connection lost")

    monkeypatch.setattr(uploader, "_playlist_request", fail)
    with pytest.raises(PlaylistMutationOutcomeUnknown) as error:
        await uploader.create_playlist("Mix")
    assert error.value.outcome_unknown is True
    assert error.value.retryable is False


@pytest.mark.asyncio
async def test_playlist_rate_limit_is_retryable(monkeypatch):
    from app.youtube.uploader import YouTubeAPIError

    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())

    async def limited(*args, **kwargs):
        return FakeResponse(status_code=429, text="rate limited")

    monkeypatch.setattr(uploader, "_playlist_request", limited)
    with pytest.raises(YouTubeAPIError) as error:
        await uploader.create_playlist("Mix")
    assert error.value.status_code == 429
    assert error.value.retryable is True


@pytest.mark.asyncio
async def test_playlist_permission_error_is_not_retryable(monkeypatch):
    from app.youtube.uploader import YouTubeAPIError

    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())

    async def denied(*args, **kwargs):
        return FakeResponse(status_code=403, text="insufficient permissions")

    monkeypatch.setattr(uploader, "_playlist_request", denied)
    with pytest.raises(YouTubeAPIError) as error:
        await uploader.create_playlist("Mix")
    assert error.value.status_code == 403
    assert error.value.retryable is False

@pytest.mark.asyncio
async def test_workflow_marks_ambiguous_creation_and_never_creates_twice():
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    from app.workflow.handlers import Workflow
    from app.youtube.uploader import PlaylistMutationOutcomeUnknown

    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("uncertain-create", "Uncertain Mix", "", "private", "queued", json.dumps([]), now, now),
        )

    class Publisher:
        def __init__(self):
            self.create_calls = 0
        async def create_playlist(self, *args):
            self.create_calls += 1
            raise PlaylistMutationOutcomeUnknown("simulated lost response")

    publisher = Publisher()
    workflow = Workflow.__new__(Workflow)
    workflow.publisher = publisher
    job = {"payload": {"playlist_id": "uncertain-create"}}

    with pytest.raises(PlaylistMutationOutcomeUnknown):
        await workflow.create_youtube_playlist(job)
    with connect() as conn:
        status = conn.execute(
            "SELECT status FROM youtube_playlists WHERE id='uncertain-create'"
        ).fetchone()["status"]
    assert status == "creation_unknown"

    with pytest.raises(RuntimeError, match="outcome is uncertain"):
        await workflow.create_youtube_playlist(job)
    assert publisher.create_calls == 1


@pytest.mark.asyncio
async def test_workflow_recovers_stale_creating_state_without_second_create():
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    from app.workflow.handlers import Workflow

    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("crashed-create", "Crashed Mix", "", "private", "creating", json.dumps([]), now, now),
        )

    class Publisher:
        def __init__(self):
            self.create_calls = 0
        async def create_playlist(self, *args):
            self.create_calls += 1
            return "PL-should-not-be-created"

    publisher = Publisher()
    workflow = Workflow.__new__(Workflow)
    workflow.publisher = publisher
    with pytest.raises(RuntimeError, match="outcome is uncertain"):
        await workflow.create_youtube_playlist({"payload": {"playlist_id": "crashed-create"}})
    assert publisher.create_calls == 0
    with connect() as conn:
        status = conn.execute(
            "SELECT status FROM youtube_playlists WHERE id='crashed-create'"
        ).fetchone()["status"]
    assert status == "creation_unknown"


@pytest.mark.asyncio
async def test_workflow_marks_definitive_playlist_creation_failure():
    import json
    from datetime import datetime, timezone
    from app.database.database import connect
    from app.workflow.handlers import Workflow
    from app.youtube.uploader import YouTubeAPIError

    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            ("denied-create", "Denied Mix", "", "private", "queued", json.dumps([]), now, now),
        )

    class Publisher:
        async def create_playlist(self, *args):
            raise YouTubeAPIError(403, "insufficient permissions")

    workflow = Workflow.__new__(Workflow)
    workflow.publisher = Publisher()
    with pytest.raises(YouTubeAPIError):
        await workflow.create_youtube_playlist({"payload": {"playlist_id": "denied-create"}})
    with connect() as conn:
        row = conn.execute(
            "SELECT status,error FROM youtube_playlists WHERE id='denied-create'"
        ).fetchone()
    assert row["status"] == "failed"
    assert "insufficient permissions" in row["error"]


@pytest.mark.asyncio
async def test_playlist_item_insert_retries_without_position_for_non_manual_playlist(monkeypatch):
    class OAuth:
        async def access_token(self):
            return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth())
    seen = []
    async def existing(_playlist_id):
        return set()
    async def request(method, url, **kwargs):
        seen.append(kwargs["json"])
        if len(seen) == 1:
            return FakeResponse(status_code=400, text='{"error":{"errors":[{"reason":"manualSortRequired"}]}}')
        return FakeResponse({"id": "playlist-item-appended"})
    monkeypatch.setattr(uploader, "list_playlist_video_ids", existing)
    monkeypatch.setattr(uploader, "_playlist_request", request)

    result = await uploader.add_video_to_playlist("playlist-1", "video-1", 4)
    assert result["id"] == "playlist-item-appended"
    assert seen[0]["snippet"]["position"] == 4
    assert "position" not in seen[1]["snippet"]


def test_youtube_rate_limit_403_is_retryable_but_quota_exhaustion_is_not():
    from app.youtube.uploader import YouTubeAPIError

    rate_limited = YouTubeAPIError(403, '{"reason":"rateLimitExceeded"}')
    quota_exhausted = YouTubeAPIError(403, '{"reason":"quotaExceeded"}')
    permission_denied = YouTubeAPIError(403, '{"reason":"playlistItemsNotAccessible"}')
    assert rate_limited.retryable is True
    assert quota_exhausted.retryable is False
    assert permission_denied.retryable is False
