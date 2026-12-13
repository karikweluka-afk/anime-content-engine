"""Authenticated human-review queue and approval workflow for publishable content."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.auth import require_api_key
from app.database.database import connect
from app.queue.queue import JobQueue

router = APIRouter(prefix="/review", tags=["review"])


class ReconciliationDecision(BaseModel):
    decision: Literal["uploaded", "not_uploaded"]
    reviewer: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=10, max_length=4000)
    video_id: str | None = Field(default=None, min_length=11, max_length=11, pattern=r"^[A-Za-z0-9_-]{11}$")


class ReviewDecision(BaseModel):
    decision: Literal["approve", "reject", "hold"]
    reviewer: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=4000)
    rights_status: Literal["original", "cleared"] | None = None
    rights_evidence: str = Field(default="", max_length=4000)
    audience_classification: Literal["made_for_kids", "not_made_for_kids"] | None = None
    privacy_status: Literal["private", "unlisted", "public"] = "private"
    ai_disclosure_required: bool = False
    ai_disclosed: bool = False


def _video_path(conn, content_id: str, content_type: str, metadata: dict | None = None):
    if content_type == "music_compilation":
        return (metadata or {}).get("video_path")
    if content_type == "music_longform":
        row = conn.execute(
            "SELECT video_path FROM longform_videos WHERE content_id=?",
            (content_id,),
        ).fetchone()
        return row["video_path"] if row else None
    row = conn.execute(
        "SELECT manifest_json FROM production_manifests WHERE content_id=?",
        (content_id,),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["manifest_json"]).get("video_path")
    except (TypeError, json.JSONDecodeError):
        return None


@router.get("/pending")
async def pending_reviews(
    limit: int = Query(default=50, ge=1, le=200),
    _auth=Depends(require_api_key),
):
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM content_items WHERE status='ready_to_publish' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        pending = []
        for row in rows:
            item = dict(row)
            meta = json.loads(item["metadata_json"] or "{}")
            if not meta.get("human_review_required", False):
                continue
            pending.append({
                "content_id": item["id"],
                "type": item["type"],
                "title": item["title"],
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
                "narration": meta.get("narration"),
                "lyrics": meta.get("lyrics"),
                "video_path": _video_path(conn, item["id"], item["type"], meta),
                "copyright_status": meta.get("copyright_status"),
                "copyright_scan_status": meta.get("copyright_scan_status"),
                "third_party_content": meta.get("third_party_content", False),
                "source_content_ids": meta.get("source_content_ids", []),
                "ai_disclosure_required": meta.get("ai_disclosure_required", False),
                "ai_disclosed": meta.get("ai_disclosed", False),
                "audience_classification": meta.get("audience_classification"),
                "privacy_status": meta.get("privacy_status", "private"),
                "policy_status": meta.get("policy_status"),
            })
    return {"pending": pending}


@router.post("/{content_id}")
async def decide_review(
    content_id: str,
    request: ReviewDecision,
    _auth=Depends(require_api_key),
):
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM content_items WHERE id=?",
            (content_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Content item not found")
        if row["status"] != "ready_to_publish":
            raise HTTPException(status_code=409, detail="Only ready_to_publish content can be reviewed")
        meta = json.loads(row["metadata_json"] or "{}")
        if request.decision == "approve":
            if row["type"] == "music_compilation":
                source_ids = list(dict.fromkeys(meta.get("source_content_ids", [])))
                if len(source_ids) < 2:
                    raise HTTPException(status_code=409, detail="Compilation has no valid source-track list")
                placeholders = ",".join("?" for _ in source_ids)
                source_rows = conn.execute(
                    f"SELECT id,metadata_json FROM content_items WHERE id IN ({placeholders})",
                    source_ids,
                ).fetchall()
                if len(source_rows) != len(source_ids):
                    raise HTTPException(status_code=409, detail="One or more compilation source tracks are missing")
                for source_row in source_rows:
                    source_meta = json.loads(source_row["metadata_json"] or "{}")
                    source_review = source_meta.get("human_review")
                    if (
                        source_meta.get("human_review_required", True) is not False
                        or not isinstance(source_review, dict)
                        or source_review.get("decision") != "approved"
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail=f"Source track {source_row['id']} must pass human review before its compilation",
                        )
                    if source_meta.get("copyright_status") not in {"original", "cleared"}:
                        raise HTTPException(
                            status_code=409,
                            detail=f"Source track {source_row['id']} has unresolved copyright status",
                        )
                    if source_meta.get("policy_status") != "pass":
                        raise HTTPException(
                            status_code=409,
                            detail=f"Source track {source_row['id']} has not passed platform-policy review",
                        )
                    if source_meta.get("third_party_content") and not source_meta.get("third_party_rights_cleared"):
                        raise HTTPException(
                            status_code=409,
                            detail=f"Source track {source_row['id']} has unresolved third-party rights",
                        )
            if request.rights_status is None or len(request.rights_evidence.strip()) < 10:
                raise HTTPException(
                    status_code=422,
                    detail="Approval requires a rights status and a meaningful rights-evidence note",
                )
            if request.audience_classification is None:
                raise HTTPException(
                    status_code=422,
                    detail="Approval requires an explicit made-for-kids audience classification",
                )
            # The reviewer may add a disclosure requirement, but cannot
            # waive one already raised by the production/provenance pipeline.
            ai_disclosure_required = bool(
                meta.get("ai_disclosure_required", False) or request.ai_disclosure_required
            )
            if ai_disclosure_required and not request.ai_disclosed:
                raise HTTPException(
                    status_code=422,
                    detail="Required synthetic/altered-content disclosure must be confirmed before approval",
                )
            video_path = _video_path(conn, content_id, row["type"], meta)
            if not video_path:
                raise HTTPException(status_code=409, detail="No rendered video is attached to this content item")

            is_cleared_third_party = request.rights_status == "cleared"
            meta.update({
                "copyright_status": request.rights_status,
                "copyright_scan_status": "cleared" if is_cleared_third_party else "not_needed_original",
                "third_party_content": is_cleared_third_party,
                "third_party_rights_cleared": True,
                "policy_status": "pass",
                "audience_classification": request.audience_classification,
                "privacy_status": request.privacy_status,
                "human_review_required": False,
                "ai_disclosure_required": ai_disclosure_required,
                "ai_disclosed": request.ai_disclosed,
                "human_review": {
                    "decision": "approved",
                    "reviewer": request.reviewer,
                    "notes": request.notes,
                    "rights_status": request.rights_status,
                    "rights_evidence": request.rights_evidence,
                    "reviewed_at": now,
                },
            })
            conn.execute(
                "UPDATE content_items SET metadata_json=?,updated_at=? WHERE id=?",
                (json.dumps(meta, sort_keys=True), now, content_id),
            )

            assets = conn.execute("SELECT id,license_status,metadata_json FROM assets").fetchall()
            for asset in assets:
                try:
                    asset_meta = json.loads(asset["metadata_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                linked_ids = set(asset_meta.get("content_ids") or [])
                if asset_meta.get("content_id"):
                    linked_ids.add(asset_meta["content_id"])
                if content_id not in linked_ids:
                    continue

                # Snapshot legacy asset-level rights for every other linked
                # content item before applying this review to only the item
                # being approved. Shared checksums must not cross-clear rights.
                rights_by_content = asset_meta.get("content_rights")
                if not isinstance(rights_by_content, dict):
                    rights_by_content = {}
                    asset_meta["content_rights"] = rights_by_content
                for linked_id in linked_ids:
                    if linked_id not in rights_by_content:
                        rights_by_content[str(linked_id)] = {
                            "license_status": asset["license_status"],
                            "rights_cleared": asset_meta.get("rights_cleared") is True,
                            "rights_basis": asset_meta.get("rights_basis"),
                            "third_party_content": bool(asset_meta.get("third_party_content", False)),
                            "third_party_rights_cleared": asset_meta.get("third_party_rights_cleared") is True,
                        }
                rights_by_content[str(content_id)] = {
                    "license_status": "commercial_ok",
                    "rights_cleared": True,
                    "rights_basis": request.rights_evidence,
                    "third_party_content": is_cleared_third_party,
                    "third_party_rights_cleared": True,
                }
                conn.execute(
                    "UPDATE assets SET metadata_json=? WHERE id=?",
                    (json.dumps(asset_meta, sort_keys=True), asset["id"]),
                )
            conn.execute(
                """INSERT INTO safety_reviews
                   (id,content_id,status,errors_json,warnings_json,flags_json,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (str(uuid.uuid4()), content_id, "human_approved", "[]", "[]", "[]", now),
            )
        else:
            meta["human_review_required"] = True
            meta["human_review"] = {
                "decision": request.decision,
                "reviewer": request.reviewer,
                "notes": request.notes,
                "reviewed_at": now,
            }
            status = "rejected" if request.decision == "reject" else row["status"]
            conn.execute(
                "UPDATE content_items SET status=?,metadata_json=?,updated_at=? WHERE id=?",
                (status, json.dumps(meta, sort_keys=True), now, content_id),
            )
            return {"ok": True, "content_id": content_id, "decision": request.decision}

    job_id = JobQueue().enqueue(
        "publish_youtube",
        {"content_id": content_id, "video_path": video_path},
        priority=60,
        idempotency_key=f"publish:youtube:{content_id}:review:{uuid.uuid4().hex}",
        compute_class="light",
    )
    return {"ok": True, "content_id": content_id, "decision": "approved", "publication_job_id": job_id}

@router.get("/publications/stuck")
async def stuck_publications(_auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute(
            """SELECT p.id AS publication_id,p.status,p.external_id,p.created_at,p.metadata_json,
                      c.id AS content_id,c.title,c.type
               FROM publications p JOIN content_items c ON c.id=p.content_item_id
               WHERE p.platform='youtube' AND p.status='publishing'
               ORDER BY p.created_at ASC"""
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        result.append(item)
    return {"publications": result}


@router.post("/publications/{content_id}/reconcile")
async def reconcile_publication(
    content_id: str,
    request: ReconciliationDecision,
    _auth=Depends(require_api_key),
):
    now = datetime.now(timezone.utc).isoformat()
    video_path = None
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT p.*,c.type,c.title,c.status AS content_status,c.metadata_json AS content_metadata
               FROM publications p JOIN content_items c ON c.id=p.content_item_id
               WHERE p.content_item_id=? AND p.platform='youtube'
               ORDER BY p.created_at DESC LIMIT 1""",
            (content_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No YouTube publication record exists")
        if row["status"] not in {"publishing", "failed"}:
            raise HTTPException(status_code=409, detail=f"Publication is already {row['status']}")
        content_meta = json.loads(row["content_metadata"] or "{}")
        if request.decision == "uploaded":
            if not request.video_id:
                raise HTTPException(status_code=422, detail="video_id is required when confirming an upload")
            publication_meta = json.loads(row["metadata_json"] or "{}")
            publication_meta["manual_reconciliation"] = {
                "decision": "uploaded",
                "reviewer": request.reviewer,
                "evidence": request.evidence,
                "reviewed_at": now,
            }
            content_meta.update({
                "youtube_video_id": request.video_id,
                "youtube_url": f"https://www.youtube.com/watch?v={request.video_id}",
                "publication_reconciliation": publication_meta["manual_reconciliation"],
            })
            conn.execute(
                "UPDATE publications SET status='published',external_id=?,published_at=?,metadata_json=? WHERE id=?",
                (request.video_id, now, json.dumps(publication_meta, sort_keys=True), row["id"]),
            )
            conn.execute(
                "UPDATE content_items SET status='published',metadata_json=?,updated_at=? WHERE id=?",
                (json.dumps(content_meta, sort_keys=True), now, content_id),
            )
            return {"ok": True, "content_id": content_id, "status": "published", "video_id": request.video_id}

        if content_meta.get("human_review_required", True):
            raise HTTPException(status_code=409, detail="Content must pass human review before a retry can be queued")
        if content_meta.get("copyright_status") not in {"original", "cleared"} or content_meta.get("policy_status") != "pass":
            raise HTTPException(status_code=409, detail="Content rights and policy review are not complete")
        video_path = _video_path(conn, content_id, row["type"], content_meta)
        if not video_path or not Path(video_path).is_file():
            raise HTTPException(status_code=409, detail="The rendered video file is unavailable for a safe retry")
        publication_meta = json.loads(row["metadata_json"] or "{}")
        publication_meta["manual_reconciliation"] = {
            "decision": "not_uploaded",
            "reviewer": request.reviewer,
            "evidence": request.evidence,
            "reviewed_at": now,
        }
        conn.execute(
            "UPDATE publications SET status='failed',metadata_json=? WHERE id=?",
            (json.dumps(publication_meta, sort_keys=True), row["id"]),
        )
        conn.execute(
            "UPDATE content_items SET status='ready_to_publish',updated_at=? WHERE id=?",
            (now, content_id),
        )

    job_id = JobQueue().enqueue(
        "publish_youtube",
        {"content_id": content_id, "video_path": video_path},
        priority=60,
        idempotency_key=f"publish:youtube:{content_id}:reconcile:{uuid.uuid4().hex}",
        compute_class="light",
    )
    return {"ok": True, "content_id": content_id, "status": "retry_queued", "job_id": job_id}
