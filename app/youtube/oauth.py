import json
import os
from pathlib import Path
import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"


class YouTubeOAuth:
    def __init__(self, token_path="data/secrets/youtube_token.json"):
        self.token_path = Path(token_path)

    def load(self):
        if not self.token_path.exists():
            return None
        return json.loads(self.token_path.read_text())

    async def access_token(self):
        token = self.load() or {}
        if token.get("access_token") and not token.get("refresh_token"):
            return token["access_token"]
        refresh = token.get("refresh_token") or os.getenv("YOUTUBE_REFRESH_TOKEN")
        client_id = os.getenv("GOOGLE_CLIENT_ID")
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
        if not refresh or not client_id or not client_secret:
            raise RuntimeError("YouTube OAuth requires GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN")
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                                   "refresh_token": refresh, "grant_type": "refresh_token"})
            if r.status_code >= 400:
                raise RuntimeError(f"Google token refresh failed: {r.status_code} {r.text[:500]}")
            data = r.json()
        token.update(data); token["refresh_token"] = refresh
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(token, indent=2), encoding="utf-8")
        return token["access_token"]
