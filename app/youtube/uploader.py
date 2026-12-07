from pathlib import Path
import httpx
from app.youtube.oauth import YouTubeOAuth
from app.youtube.publisher import PublishResult


class UploadOutcomeUnknown(RuntimeError):
    """The remote upload may have completed; never start a duplicate upload."""

    outcome_unknown = True
    retryable = False


class YouTubeResumableUploader:
    """Official YouTube resumable uploader with chunked transfer and retry."""
    INIT_URL = "https://www.googleapis.com/upload/youtube/v3/videos"

    def __init__(self, oauth=None, timeout=120, chunk_size=8 * 1024 * 1024):
        self.oauth = oauth or YouTubeOAuth()
        self.timeout = timeout
        self.chunk_size = max(256 * 1024, int(chunk_size))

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
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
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
        return PublishResult(external_id=vid, status="published", url=f"https://www.youtube.com/watch?v={vid}", raw=result)
