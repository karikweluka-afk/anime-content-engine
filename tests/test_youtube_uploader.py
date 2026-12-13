import pytest
from app.youtube.uploader import YouTubeResumableUploader


@pytest.mark.asyncio
async def test_thumbnail_upload_uses_youtube_thumbnails_set_endpoint(tmp_path, monkeypatch):
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"jpeg-thumbnail")
    calls = []

    class Response:
        status_code = 200
        text = "{}"

    class Client:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()

    monkeypatch.setattr("app.youtube.uploader.httpx.AsyncClient", Client)
    result = await YouTubeResumableUploader().upload_thumbnail("video-1", image, "access-token")
    assert result["status"] == "uploaded"
    assert calls[0][0].endswith("/thumbnails/set")
    assert calls[0][1]["params"]["videoId"] == "video-1"
    assert calls[0][1]["headers"]["Content-Type"] == "image/jpeg"
    assert calls[0][1]["content"] == b"jpeg-thumbnail"


@pytest.mark.asyncio
async def test_thumbnail_upload_rejects_files_over_youtube_size_limit(tmp_path):
    image = tmp_path / "too-large.jpg"
    with image.open("wb") as handle:
        handle.truncate(YouTubeResumableUploader.MAX_THUMBNAIL_BYTES + 1)
    result = await YouTubeResumableUploader().upload_thumbnail("video-1", image, "access-token")
    assert result["status"] == "failed"
    assert "50 MB" in result["error"]

@pytest.mark.asyncio
async def test_publish_rejects_untrusted_resumable_upload_host_before_put(tmp_path, monkeypatch):
    from types import SimpleNamespace

    video = tmp_path / "video.mp4"
    video.write_bytes(b"video bytes")

    class OAuth:
        async def access_token(self):
            return "sensitive-oauth-token"

    calls = []
    class Response:
        status_code = 200
        text = "{}"
        headers = {"location": "https://attacker.example/upload"}

    class Client:
        def __init__(self, *args, **kwargs):
            assert kwargs.get("follow_redirects") is False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs))
            return Response()
        async def put(self, url, **kwargs):
            calls.append(("PUT", url, kwargs))
            raise AssertionError("untrusted upload URL must never receive a request")

    monkeypatch.setattr("app.youtube.uploader.httpx.AsyncClient", Client)
    uploader = YouTubeResumableUploader(oauth=OAuth())
    metadata = SimpleNamespace(
        title="Title", description="Description", tags=[], category_id="24",
        privacy="private", made_for_kids=False, contains_synthetic_media=True,
    )
    with pytest.raises(RuntimeError, match="unsafe resumable upload URL"):
        await uploader.publish(video, metadata)
    assert len(calls) == 1
    assert calls[0][0] == "POST"
    assert calls[0][2]["headers"]["Authorization"] == "Bearer sensitive-oauth-token"
