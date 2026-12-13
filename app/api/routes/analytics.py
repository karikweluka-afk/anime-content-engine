"""Authenticated access to playlist-level YouTube analytics."""
import json
import os
from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.auth import require_api_key
from app.analytics.store import AnalyticsStore

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/playlists/{playlist_id}/segments")
async def playlist_segments(
    playlist_id: str,
    segment_type: str | None = Query(default=None, min_length=1, max_length=80),
    _auth=Depends(require_api_key),
):
    if not playlist_id or len(playlist_id) > 200 or "/" in playlist_id or "\\" in playlist_id:
        raise HTTPException(status_code=400, detail="Invalid playlist ID")
    rows = AnalyticsStore().playlist_segment_breakdown(
        channel_id=os.getenv("YOUTUBE_CHANNEL_ID", ""),
        playlist_id=playlist_id,
        segment_type=segment_type,
    )
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["metrics"] = json.loads(item.pop("metrics_json") or "{}")
        except (TypeError, ValueError):
            item["metrics"] = {}
        result.append(item)
    return {"playlist_id": playlist_id, "segments": result}
