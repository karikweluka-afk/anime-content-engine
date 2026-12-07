import json

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.auth import require_api_key
from app.database.database import connect
from app.queue.queue import JobQueue

router = APIRouter(prefix="/research", tags=["research"])


@router.get("/blocked")
async def list_blocked_research(
    limit: int = Query(default=50, ge=1, le=200),
    _auth=Depends(require_api_key),
):
    with connect() as conn:
        rows = conn.execute(
            """SELECT id,source_event_id,title,status,metadata_json,updated_at
               FROM content_items WHERE status='research_blocked'
               ORDER BY updated_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        metadata = json.loads(item.pop("metadata_json") or "{}")
        item["research_status"] = metadata.get("research_status")
        item["research_result"] = metadata.get("research_result")
        item["research_attempts"] = metadata.get("research_attempts", 0)
        items.append(item)
    return {"blocked": items}


@router.post("/{content_id}/retry", status_code=202)
async def retry_blocked_research(content_id: str, _auth=Depends(require_api_key)):
    queue = JobQueue()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id,source_event_id,status,metadata_json FROM content_items WHERE id=?",
            (content_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Content item not found")
        if row["status"] != "research_blocked":
            raise HTTPException(status_code=409, detail="Only research_blocked items can be retried")
        if not row["source_event_id"]:
            raise HTTPException(status_code=409, detail="Content item has no linked release event")
        metadata = json.loads(row["metadata_json"] or "{}")
        attempts = int(metadata.get("research_attempts", 0)) + 1
        metadata["research_attempts"] = attempts
        metadata["research_status"] = "retry_queued"
        metadata.pop("research_result", None)
        job_id = queue.enqueue_conn(
            conn,
            "research_release",
            {"content_id": content_id},
            priority=65,
            max_attempts=3,
            idempotency_key=f"research:retry:{content_id}:{attempts}",
            compute_class="light",
        )
        conn.execute(
            "UPDATE content_items SET status='researching',metadata_json=?,updated_at=datetime('now') WHERE id=?",
            (json.dumps(metadata, sort_keys=True), content_id),
        )
    return {"ok": True, "content_id": content_id, "job_id": job_id, "attempt": attempts}
