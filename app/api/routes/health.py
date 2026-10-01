from fastapi import APIRouter, HTTPException
from app.database.database import connect
from app.queue.queue import JobQueue

router = APIRouter(tags=["system"])

@router.get("/health")
async def health():
    try:
        with connect() as conn:
            conn.execute("SELECT 1").fetchone()
        counts = JobQueue().counts()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"database unavailable: {exc}")
    return {"status": "ok", "database": "ok", "jobs": counts}
