"""OAuth token cache for YouTube Data and Analytics API access."""
import json
import os
import time
from pathlib import Path
import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"


class YouTubeOAuth:
    def __init__(self, token_path="data/secrets/youtube_token.json"):
        self.token_path = Path(token_path)

    def load(self):
        if not self.token_path.exists():
            return None
        return json.loads(self.token_path.read_text(encoding="utf-8"))

    async def access_token(self):
        token = self.load() or {}
        refresh = token.get("refresh_token") or os.getenv("YOUTUBE_REFRESH_TOKEN")
        expires_at = token.get("expires_at")
        if token.get("access_token"):
            try:
                valid = expires_at is not None and float(expires_at) > time.time() + 60
            except (TypeError, ValueError):
                valid = False
            if valid:
                return token["access_token"]
            if not refresh and expires_at is None:
                return token["access_token"]
        client_id = os.getenv("GOOGLE_CLIENT_ID")
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
        if not refresh or not client_id or not client_secret:
            raise RuntimeError(
                "YouTube OAuth requires GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN"
            )
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            response = await client.post(
                TOKEN_URL,
                data={
                    "client_id": client_id, "client_secret": client_secret,
                    "refresh_token": refresh, "grant_type": "refresh_token",
                },
            )
        if response.status_code >= 400:
            raise RuntimeError(f"Google token refresh failed: {response.status_code} {response.text[:500]}")
        data = response.json()
        access_token = data.get("access_token")
        if not access_token:
            raise RuntimeError("Google token refresh response did not contain an access token")
        token.update(data)
        token["refresh_token"] = refresh
        token["expires_at"] = time.time() + int(data.get("expires_in", 3600))
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.token_path.with_name(self.token_path.name + ".tmp")
        temporary.write_text(json.dumps(token, indent=2), encoding="utf-8")
        os.replace(temporary, self.token_path)
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass
        return access_token
