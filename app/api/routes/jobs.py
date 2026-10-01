from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from app.queue.queue import JobQueue
from app.api.auth import require_api_key

router = APIRouter(prefix="/jobs", tags=["jobs"])
queue = JobQueue()


class JobRequest(BaseModel):
    type: str = Field(min_length=1)
    payload: dict = Field(default_factory=dict)
    priority: int = Field(default=50, ge=0, le=100)
    max_attempts: int = Field(default=3, ge=1, le=20)


@router.post("", status_code=201)
async def create_job(request: JobRequest, _auth=Depends(require_api_key)):
    job_id = queue.enqueue(
        request.type,
        request.payload,
        priority=request.priority,
        max_attempts=request.max_attempts,
    )
    return queue.get(job_id)


@router.get("/counts")
async def job_counts(_auth=Depends(require_api_key)):
    return queue.counts()


@router.get("/{job_id}")
async def get_job(job_id: str, _auth=Depends(require_api_key)):
    job = queue.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
