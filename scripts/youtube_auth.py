"""One-time local OAuth bootstrap for a Google Desktop OAuth client.

Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, then run this script locally.
It prints an authorization URL, waits on localhost, exchanges the callback code,
and stores data/secrets/youtube_token.json. Keep the token file and refresh token
secret; copy the refresh token into YOUTUBE_REFRESH_TOKEN on the cloud host.
"""
import asyncio
import json
import os
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

REDIRECT = "http://localhost:8765/oauth2callback"
SCOPES = "https://www.googleapis.com/auth/youtube.force-ssl https://www.googleapis.com/auth/yt-analytics.readonly"


def main():
    client_id = os.environ["GOOGLE_CLIENT_ID"]
    client_secret = os.environ["GOOGLE_CLIENT_SECRET"]
    state = os.urandom(16).hex()
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("error"):
                result["error"] = query["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authorization was not completed. You can close this window.")
                return
            if query.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Invalid OAuth state. Retry authorization from the printed URL.")
                return
            result["code"] = query.get("code", [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Authorization received. You can close this window.")

        def log_message(self, *_):
            pass

    server = HTTPServer(("localhost", 8765), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    print("Open this URL in a browser:\n", url)
    try:
        webbrowser.open(url)
    except Exception:
        pass

    deadline = time.monotonic() + int(os.getenv("YOUTUBE_OAUTH_TIMEOUT_SECONDS", "300"))
    try:
        while "code" not in result and "error" not in result:
            if time.monotonic() >= deadline:
                raise TimeoutError("OAuth callback was not received within five minutes")
            time.sleep(0.2)
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)

    if result.get("error"):
        raise RuntimeError(f"Google OAuth was not completed: {result['error']}")
    if not result.get("code"):
        raise RuntimeError("Google OAuth callback did not contain an authorization code")

    async def exchange():
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": result["code"],
                    "redirect_uri": REDIRECT,
                    "grant_type": "authorization_code",
                },
            )
            response.raise_for_status()
            return response.json()

    token = asyncio.run(exchange())
    token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
    if not token.get("refresh_token"):
        raise RuntimeError("Google did not return a refresh token; revoke app access and authorize again with consent")
    path = "data/secrets/youtube_token.json"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as token_file:
        json.dump(token, token_file, indent=2)
    print(f"Saved {path}. Keep this file private; copy refresh_token into the cloud .env securely.")
    

if __name__ == "__main__":
    main()
