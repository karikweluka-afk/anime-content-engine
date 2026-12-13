import json
import time
import pytest
from app.youtube.oauth import YouTubeOAuth


@pytest.mark.asyncio
async def test_oauth_reuses_access_token_until_expiry_margin(tmp_path, monkeypatch):
    path = tmp_path / "token.json"
    path.write_text(json.dumps({
        "access_token": "cached-token", "refresh_token": "refresh",
        "expires_at": time.time() + 600,
    }))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")

    class NoNetwork:
        def __init__(self, *args, **kwargs):
            raise AssertionError("valid access token should not trigger a refresh")

    monkeypatch.setattr("app.youtube.oauth.httpx.AsyncClient", NoNetwork)
    assert await YouTubeOAuth(path).access_token() == "cached-token"


@pytest.mark.asyncio
async def test_oauth_refreshes_expired_token_and_persists_new_expiry(tmp_path, monkeypatch):
    path = tmp_path / "token.json"
    path.write_text(json.dumps({
        "access_token": "expired-token", "refresh_token": "refresh",
        "expires_at": time.time() - 10,
    }))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")

    class Response:
        status_code = 200
        text = ""
        def json(self):
            return {"access_token": "fresh-token", "expires_in": 3600}

    class Client:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def post(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr("app.youtube.oauth.httpx.AsyncClient", Client)
    assert await YouTubeOAuth(path).access_token() == "fresh-token"
    saved = json.loads(path.read_text())
    assert saved["access_token"] == "fresh-token"
    assert saved["refresh_token"] == "refresh"
    assert saved["expires_at"] > time.time()
