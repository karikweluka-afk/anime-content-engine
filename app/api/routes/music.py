"""Authenticated API for managing character-driven music production."""
from __future__ import annotations

import json
import hashlib
import os
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.auth import require_api_key
from app.content.music_catalog import CharacterProfile, CharacterStore
from app.database.database import connect
from app.queue.queue import JobQueue

router = APIRouter(prefix="/music", tags=["music"])


class MusicCompilationRequest(BaseModel):
    content_ids: list[str] = Field(min_length=2, max_length=50)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)


class CharacterProfileRequest(BaseModel):
    character: str = Field(min_length=1, max_length=120)
    anime: str = Field(min_length=1, max_length=120)
    personality: str = Field(min_length=1, max_length=4000)
    story: str = Field(min_length=1, max_length=6000)
    relationships: str = Field(default="", max_length=3000)
    emotional_state: str = Field(default="", max_length=2000)
    aesthetic: str = Field(default="", max_length=2000)
    musical_direction: str = Field(default="", max_length=3000)
    primary_instruments: list[str] | None = None
    supporting_instruments: list[str] | None = None
    textures: list[str] | None = None
    excluded_instruments: list[str] | None = None
    tags: list[str] | None = None


@router.get("/characters")
async def list_characters(_auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM character_profiles ORDER BY anime, character"
        ).fetchall()
    result = []
    json_fields = (
        "primary_instruments_json", "supporting_instruments_json",
        "textures_json", "excluded_instruments_json", "tags_json",
    )
    for row in rows:
        item = dict(row)
        for field in json_fields:
            item[field.removesuffix("_json")] = json.loads(item.pop(field) or "[]")
        result.append(item)
    return {"characters": result}


@router.post("/characters", status_code=201)
async def upsert_character(request: CharacterProfileRequest, _auth=Depends(require_api_key)):
    profile = CharacterProfile(**request.model_dump())
    profile_id = CharacterStore().upsert(profile)
    return {"ok": True, "id": profile_id, "character": profile.character, "anime": profile.anime}


@router.post("/plan", status_code=202)
async def plan_music(
    limit: int = Query(default=3, ge=1, le=20),
    force: bool = Query(default=False),
    _auth=Depends(require_api_key),
):
    if os.getenv("MUSIC_ENABLED", "0") != "1":
        raise HTTPException(
            status_code=409,
            detail="Music generation is disabled until a no-cost commercial music provider is configured and explicitly enabled.",
        )
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM character_profiles").fetchone()["n"]
    if not count:
        raise HTTPException(
            status_code=409,
            detail="Add at least one character profile before scheduling music production",
        )
    job_id = JobQueue().enqueue(
        "plan_music",
        {"limit": limit, "force": force},
        priority=70,
        idempotency_key=None,
        compute_class="light",
    )
    return {"ok": True, "job_id": job_id, "profiles_available": count, "limit": limit, "force": force}


@router.get("/releases")
async def list_music_releases(limit: int = Query(default=50, ge=1, le=200), _auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.id, c.title, c.status, c.metadata_json, c.created_at, c.updated_at,
                      v.video_path, v.duration_seconds, v.status AS video_status,
                      s.audio_asset_id, s.provider_id,
                      p.external_id AS youtube_video_id, p.status AS publication_status
               FROM content_items c
               LEFT JOIN longform_videos v ON v.content_id=c.id
               LEFT JOIN songs s ON s.content_id=c.id
               LEFT JOIN publications p ON p.content_item_id=c.id AND p.platform='youtube'
               WHERE c.type='music_longform'
               ORDER BY c.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    releases = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        releases.append(item)
    return {"releases": releases}

@router.post("/compile", status_code=202)
async def compile_music(request: MusicCompilationRequest, _auth=Depends(require_api_key)):
    if len(set(request.content_ids)) != len(request.content_ids):
        raise HTTPException(status_code=422, detail="content_ids must be unique")
    digest = hashlib.sha256(
        (request.title + "|" + "|".join(sorted(request.content_ids))).encode("utf-8")
    ).hexdigest()[:20]
    job_id = JobQueue().enqueue(
        "compile_music",
        {
            "content_ids": request.content_ids,
            "title": request.title,
            "description": request.description,
        },
        priority=65,
        idempotency_key=f"compile-music:{digest}",
        compute_class="heavy",
    )
    return {"ok": True, "job_id": job_id, "source_count": len(request.content_ids)}



class YouTubePlaylistRequest(BaseModel):
    content_ids: list[str] = Field(min_length=1, max_length=50)
    title: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=5000)
    privacy_status: str = Field(default="private", pattern="^(private|unlisted|public)$")


@router.post("/playlists", status_code=202)
async def create_youtube_playlist(request: YouTubePlaylistRequest, _auth=Depends(require_api_key)):
    if len(set(request.content_ids)) != len(request.content_ids):
        raise HTTPException(status_code=422, detail="content_ids must be unique")
    placeholders = ",".join("?" for _ in request.content_ids)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            f"""SELECT c.id, p.external_id, p.status
                FROM content_items c
                JOIN publications p ON p.content_item_id=c.id AND p.platform='youtube'
                WHERE c.id IN ({placeholders})""",
            request.content_ids,
        ).fetchall()
        published = {row["id"]: row for row in rows if row["status"] == "published" and row["external_id"]}
        missing = [content_id for content_id in request.content_ids if content_id not in published]
        if missing:
            raise HTTPException(
                status_code=409,
                detail={"message": "Every playlist item must already be published on YouTube", "content_ids": missing},
            )
        import uuid
        from datetime import datetime, timezone
        playlist_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """INSERT INTO youtube_playlists
               (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (playlist_id, request.title, request.description, request.privacy_status,
             "queued", json.dumps(request.content_ids), now, now),
        )
        job_id = JobQueue().enqueue_conn(
            conn, "create_youtube_playlist", {"playlist_id": playlist_id},
            priority=60, idempotency_key=f"youtube-playlist:{playlist_id}", compute_class="light",
        )
    return {"ok": True, "playlist_id": playlist_id, "job_id": job_id, "item_count": len(request.content_ids)}


class YouTubePlaylistReconcileRequest(BaseModel):
    youtube_playlist_id: str = Field(min_length=5, max_length=128, pattern="^[A-Za-z0-9_-]+$")


@router.post("/playlists/{playlist_id}/reconcile", status_code=202)
async def reconcile_youtube_playlist(
    playlist_id: str,
    request: YouTubePlaylistReconcileRequest,
    _auth=Depends(require_api_key),
):
    """Attach a playlist ID verified by the channel owner after an ambiguous create result."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM youtube_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Playlist record not found")
        if row["status"] != "creation_unknown" or row["youtube_playlist_id"]:
            raise HTTPException(status_code=409, detail="Wait until the worker marks playlist creation as uncertain, then reconcile it")
        cur = conn.execute(
            """UPDATE youtube_playlists SET youtube_playlist_id=?,status='adding_items',
               error=NULL,updated_at=datetime('now') WHERE id=? AND status='creation_unknown'
               AND youtube_playlist_id IS NULL""",
            (request.youtube_playlist_id, playlist_id),
        )
        if cur.rowcount != 1:
            raise HTTPException(status_code=409, detail="Playlist state changed; refresh its status before reconciling")
        job_id = JobQueue().enqueue_conn(
            conn, "create_youtube_playlist", {"playlist_id": playlist_id},
            priority=60,
            idempotency_key=f"youtube-playlist-reconcile:{playlist_id}:{request.youtube_playlist_id}",
            compute_class="light",
        )
    return {"ok": True, "playlist_id": playlist_id, "youtube_playlist_id": request.youtube_playlist_id, "job_id": job_id}


class YouTubePlaylistNotCreatedRequest(BaseModel):
    confirmed: bool


@router.post("/playlists/{playlist_id}/confirm-not-created")
async def confirm_youtube_playlist_not_created(
    playlist_id: str,
    request: YouTubePlaylistNotCreatedRequest,
    _auth=Depends(require_api_key),
):
    """Owner confirms in YouTube Studio that an uncertain create request made no playlist."""
    if request.confirmed is not True:
        raise HTTPException(status_code=422, detail="Explicit confirmation is required")
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM youtube_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Playlist record not found")
        if row["status"] != "creation_unknown" or row["youtube_playlist_id"]:
            raise HTTPException(status_code=409, detail="Only an uncertain creation without a saved remote ID can be confirmed absent")
        conn.execute(
            """UPDATE youtube_playlists SET status='failed',error=?,updated_at=datetime('now')
               WHERE id=? AND status='creation_unknown' AND youtube_playlist_id IS NULL""",
            ("Owner confirmed no matching playlist exists in YouTube Studio; safe to retry creation", playlist_id),
        )
    return {"ok": True, "playlist_id": playlist_id, "status": "failed", "can_retry": True}


@router.post("/playlists/{playlist_id}/retry", status_code=202)
async def retry_youtube_playlist(playlist_id: str, _auth=Depends(require_api_key)):
    """Resume a definitively failed or partially populated playlist without creating a second playlist."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM youtube_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Playlist record not found")
        if row["status"] not in {"failed", "partial"}:
            raise HTTPException(status_code=409, detail="Only failed or partially populated playlists can be retried")
        next_status = "adding_items" if row["youtube_playlist_id"] else "queued"
        conn.execute(
            "UPDATE youtube_playlists SET status=?,error=NULL,updated_at=datetime('now') WHERE id=?",
            (next_status, playlist_id),
        )
        import uuid
        job_id = JobQueue().enqueue_conn(
            conn, "create_youtube_playlist", {"playlist_id": playlist_id},
            priority=60,
            idempotency_key=f"youtube-playlist-retry:{playlist_id}:{uuid.uuid4().hex}",
            compute_class="light",
        )
    return {"ok": True, "playlist_id": playlist_id, "job_id": job_id, "status": next_status}


@router.get("/playlists")
async def list_youtube_playlists(limit: int = Query(default=50, ge=1, le=200), _auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM youtube_playlists ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        playlists = []
        for row in rows:
            item = dict(row)
            item["content_ids"] = json.loads(item.pop("content_ids_json") or "[]")
            item["items"] = [
                dict(entry) for entry in conn.execute(
                    """SELECT content_item_id,youtube_video_id,position,status,error
                       FROM youtube_playlist_items WHERE playlist_id=? ORDER BY position""",
                    (row["id"],),
                ).fetchall()
            ]
            playlists.append(item)
    return {"playlists": playlists}


@router.get("/compilations")
async def list_compilations(limit: int = Query(default=50, ge=1, le=200), _auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.id,c.title,c.status,c.metadata_json,c.created_at,c.updated_at,
                      p.external_id AS youtube_video_id,p.status AS publication_status
               FROM content_items c
               LEFT JOIN publications p ON p.content_item_id=c.id AND p.platform='youtube'
               WHERE c.type='music_compilation'
               ORDER BY c.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    compilations = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        compilations.append(item)
    return {"compilations": compilations}
