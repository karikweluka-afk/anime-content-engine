from pathlib import Path
from urllib.parse import urlparse
import httpx
from app.youtube.oauth import YouTubeOAuth
from app.youtube.publisher import PublishResult


class UploadOutcomeUnknown(RuntimeError):
    """The remote upload may have completed; never start a duplicate upload."""

    outcome_unknown = True
    retryable = False


class PlaylistMutationOutcomeUnknown(RuntimeError):
    outcome_unknown = True
    retryable = False


class YouTubeAPIError(RuntimeError):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = int(status_code)
        self.retryable = self.status_code in {408, 429} or (
            self.status_code == 403 and any(
                reason in message for reason in ("rateLimitExceeded", "userRateLimitExceeded")
            )
        )


class YouTubeResumableUploader:
    """Official YouTube resumable uploader with chunked transfer and retry."""
    INIT_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
    MAX_THUMBNAIL_BYTES = 50 * 1024 * 1024

    def __init__(self, oauth=None, timeout=120, chunk_size=8 * 1024 * 1024):
        self.oauth = oauth or YouTubeOAuth()
        self.timeout = timeout
        self.chunk_size = max(256 * 1024, int(chunk_size))


    async def _playlist_request(self, method, url, *, token, **kwargs):
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            return await client.request(
                method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs
            )

    async def create_playlist(self, title, description="", privacy_status="private"):
        """Create a channel playlist. Ambiguous transport failures must be reconciled manually."""
        from httpx import TransportError
        token = await self.oauth.access_token()
        try:
            response = await self._playlist_request(
                "POST", "https://www.googleapis.com/youtube/v3/playlists",
                token=token, params={"part": "snippet,status"},
                json={"snippet": {"title": title, "description": description},
                      "status": {"privacyStatus": privacy_status}},
            )
        except TransportError as exc:
            raise PlaylistMutationOutcomeUnknown("Playlist creation outcome is unknown; reconcile it in YouTube Studio before retrying") from exc
        if response.status_code >= 500:
            raise PlaylistMutationOutcomeUnknown(f"Playlist creation outcome is unknown: HTTP {response.status_code}")
        if response.status_code >= 400:
            raise YouTubeAPIError(response.status_code, f"YouTube playlist creation failed: {response.status_code} {response.text[:1000]}")
        playlist_id = response.json().get("id")
        if not playlist_id:
            raise PlaylistMutationOutcomeUnknown("YouTube may have created the playlist but returned no playlist ID")
        return playlist_id

    async def list_playlist_video_ids(self, playlist_id):
        token = await self.oauth.access_token()
        result = set()
        page_token = None
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            while True:
                params = {"part": "snippet", "playlistId": playlist_id, "maxResults": 50}
                if page_token:
                    params["pageToken"] = page_token
                response = await client.get(
                    "https://www.googleapis.com/youtube/v3/playlistItems",
                    params=params, headers={"Authorization": f"Bearer {token}"},
                )
                if response.status_code >= 400:
                    raise YouTubeAPIError(response.status_code, f"YouTube playlist lookup failed: {response.status_code} {response.text[:1000]}")
                data = response.json()
                for item in data.get("items", []):
                    video_id = (item.get("snippet") or {}).get("resourceId", {}).get("videoId")
                    if video_id:
                        result.add(video_id)
                page_token = data.get("nextPageToken")
                if not page_token:
                    return result

    async def add_video_to_playlist(self, playlist_id, video_id, position):
        """Add a video once; reconcile uncertain POST results by reading playlist membership."""
        from httpx import TransportError
        existing = await self.list_playlist_video_ids(playlist_id)
        if video_id in existing:
            return {"video_id": video_id, "already_present": True}
        token = await self.oauth.access_token()
        try:
            response = await self._playlist_request(
                "POST", "https://www.googleapis.com/youtube/v3/playlistItems",
                token=token, params={"part": "snippet"},
                json={"snippet": {"playlistId": playlist_id,
                                  "position": int(position),
                                  "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
            )
        except TransportError as exc:
            if video_id in await self.list_playlist_video_ids(playlist_id):
                return {"video_id": video_id, "already_present": True}
            raise PlaylistMutationOutcomeUnknown(f"Adding video {video_id} has an unknown outcome") from exc
        if response.status_code >= 500:
            if video_id in await self.list_playlist_video_ids(playlist_id):
                return {"video_id": video_id, "already_present": True}
            raise PlaylistMutationOutcomeUnknown(f"Adding video {video_id} has an unknown outcome: HTTP {response.status_code}")
        if response.status_code == 400 and "manualSortRequired" in response.text:
            # A playlist can be configured for non-manual ordering. Retry once
            # without an explicit position; the API will append the item.
            try:
                response = await self._playlist_request(
                    "POST", "https://www.googleapis.com/youtube/v3/playlistItems",
                    token=token, params={"part": "snippet"},
                    json={"snippet": {"playlistId": playlist_id,
                                      "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
                )
            except TransportError as exc:
                if video_id in await self.list_playlist_video_ids(playlist_id):
                    return {"video_id": video_id, "already_present": True}
                raise PlaylistMutationOutcomeUnknown(f"Adding video {video_id} has an unknown outcome") from exc
            if response.status_code >= 500:
                if video_id in await self.list_playlist_video_ids(playlist_id):
                    return {"video_id": video_id, "already_present": True}
                raise PlaylistMutationOutcomeUnknown(f"Adding video {video_id} has an unknown outcome: HTTP {response.status_code}")
        if response.status_code >= 400:
            if video_id in await self.list_playlist_video_ids(playlist_id):
                return {"video_id": video_id, "already_present": True}
            raise YouTubeAPIError(response.status_code, f"YouTube playlist item insert failed: {response.status_code} {response.text[:1000]}")
        return response.json()


    async def upload_thumbnail(self, video_id, thumbnail_path, token):
        if not thumbnail_path:
            return {"status": "not_requested"}
        path = Path(thumbnail_path)
        if not path.is_file():
            return {"status": "failed", "error": "thumbnail file does not exist"}
        if path.stat().st_size <= 0 or path.stat().st_size > self.MAX_THUMBNAIL_BYTES:
            return {"status": "failed", "error": "thumbnail must be non-empty and no larger than 50 MB"}
        content_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
                response = await client.post(
                    "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                    params={"videoId": video_id, "uploadType": "media"},
                    headers={"Authorization": f"Bearer {token}", "Content-Type": content_type},
                    content=path.read_bytes(),
                )
        except httpx.TransportError as exc:
            return {"status": "unknown", "error": str(exc)[:400]}
        if response.status_code >= 400:
            return {"status": "failed", "error": f"HTTP {response.status_code}: {response.text[:500]}"}
        return {"status": "uploaded"}

    async def publish(self, video_path, metadata):
        path = Path(video_path)
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.stat().st_size <= 0:
            raise ValueError("Cannot upload an empty video")
        token = await self.oauth.access_token()
        body = {
            "snippet": {"title": metadata.title, "description": metadata.description,
                        "tags": metadata.tags, "categoryId": metadata.category_id},
            "status": {
                "privacyStatus": metadata.privacy,
                "selfDeclaredMadeForKids": bool(metadata.made_for_kids),
                "containsSyntheticMedia": bool(metadata.contains_synthetic_media),
            },
        }
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                   "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(path.stat().st_size)}
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            try:
                r = await client.post(self.INIT_URL, params={"part": "snippet,status"}, headers=headers, json=body)
            except httpx.TransportError as exc:
                raise UploadOutcomeUnknown("Upload session creation outcome is unknown; reconcile before retrying") from exc
            if r.status_code >= 500:
                raise UploadOutcomeUnknown(f"YouTube upload initialization outcome is unknown: {r.status_code}")
            if r.status_code >= 400:
                raise RuntimeError(f"YouTube upload initialization failed: {r.status_code} {r.text[:1000]}")
            upload_url = r.headers.get("location")
            if not upload_url:
                raise UploadOutcomeUnknown("YouTube returned no resumable upload URL; reconcile before retrying")
            parsed_upload_url = urlparse(upload_url)
            if (
                parsed_upload_url.scheme != "https"
                or parsed_upload_url.hostname != "www.googleapis.com"
                or parsed_upload_url.port not in (None, 443)
                or parsed_upload_url.username is not None
                or parsed_upload_url.password is not None
                or parsed_upload_url.path.rstrip("/") != "/upload/youtube/v3/videos"
                or parsed_upload_url.fragment
            ):
                raise RuntimeError("YouTube returned an unsafe resumable upload URL; refusing to send the OAuth token")

            total = path.stat().st_size
            offset = 0
            with path.open("rb") as fh:
                while offset < total:
                    chunk = fh.read(self.chunk_size)
                    if not chunk:
                        break
                    end = offset + len(chunk) - 1
                    put_headers = {"Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                                   "Content-Length": str(len(chunk)), "Content-Range": f"bytes {offset}-{end}/{total}"}
                    try:
                        up = await client.put(upload_url, headers=put_headers, content=chunk)
                    except httpx.TransportError as exc:
                        raise UploadOutcomeUnknown("Video chunk upload outcome is unknown; reconcile before retrying") from exc
                    if up.status_code >= 500:
                        raise UploadOutcomeUnknown(f"YouTube chunk upload outcome is unknown: {up.status_code}")
                    if up.status_code in (200, 201):
                        result = up.json()
                        offset = total
                        break
                    if up.status_code == 308:
                        range_header = up.headers.get("range", "")
                        if "-" in range_header:
                            offset = int(range_header.rsplit('-', 1)[1]) + 1
                            fh.seek(offset)
                        else:
                            offset = end + 1
                        continue
                    raise RuntimeError(f"YouTube upload failed: {up.status_code} {up.text[:1000]}")
                else:
                    raise RuntimeError("YouTube upload ended without a final response")
        vid = result.get("id")
        if not vid:
            raise UploadOutcomeUnknown("YouTube may have accepted the video but returned no video id; reconcile before retrying")
        thumbnail_result = await self.upload_thumbnail(vid, getattr(metadata, "thumbnail_path", None), token)
        result["thumbnail_upload"] = thumbnail_result
        return PublishResult(external_id=vid, status="published", url=f"https://www.youtube.com/watch?v={vid}", raw=result)
