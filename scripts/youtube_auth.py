"""One-time local OAuth bootstrap for a Google Desktop OAuth client.

Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, then run this script locally.
It prints an authorization URL, waits on localhost, exchanges the callback code,
and stores data/secrets/youtube_token.json. Copy the resulting refresh token into
YOUTUBE_REFRESH_TOKEN for cloud deployment if desired; keep it secret.
"""
import asyncio
import json
import os
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
import httpx

REDIRECT = "http://localhost:8765/oauth2callback"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/yt-analytics.readonly"


def main():
    client_id = os.environ["GOOGLE_CLIENT_ID"]
    client_secret = os.environ["GOOGLE_CLIENT_SECRET"]
    state = os.urandom(16).hex()
    params = {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
              "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state}
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_response(400); self.end_headers(); return
            result["code"] = q.get("code", [""])[0]
            self.send_response(200); self.end_headers(); self.wfile.write(b"Authorization received. You can close this window.")
        def log_message(self, *_): pass

    server = HTTPServer(("localhost", 8765), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    print("Open this URL in a browser:\n", url)
    try: webbrowser.open(url)
    except Exception: pass
    while "code" not in result:
        import time; time.sleep(0.2)
    server.server_close()
    async def exchange():
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post("https://oauth2.googleapis.com/token", data={"client_id":client_id,"client_secret":client_secret,
                "code":result["code"],"redirect_uri":REDIRECT,"grant_type":"authorization_code"})
            r.raise_for_status(); return r.json()
    token = asyncio.run(exchange())
    path = "data/secrets/youtube_token.json"; os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w", encoding="utf-8").write(json.dumps(token, indent=2))
    print(f"Saved {path}")

if __name__ == "__main__": main()
