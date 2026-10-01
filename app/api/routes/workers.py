"""Authenticated control-plane API for distributed workers.

Workers do not share the controller's SQLite file. They lease jobs through this
API and acknowledge them with the lease token, preventing stale/foreign workers
from completing somebody else's job.
"""
import os
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, Field

from app.api.auth import require_api_key
from app.database.database import connect
from app.infrastructure.compute_pool import ComputeNode, upsert_node, heartbeat_node
from app.queue.queue import JobQueue

router = APIRouter(prefix="/workers", tags=["workers"])
queue = JobQueue()


class NodeRegistration(BaseModel):
    node_id: str = Field(min_length=1, max_length=200)
    cpu: float = Field(gt=0, le=1024)
    memory_gb: float = Field(gt=0, le=4096)
    classes: list[str] = Field(default_factory=lambda: ["light"])
    persistent: bool = True
    burst: bool = False
    max_heavy_jobs: int = Field(default=1, ge=1, le=64)
    metadata: dict = Field(default_factory=dict)


class ClaimRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=200)
    compute_classes: list[str] = Field(default_factory=lambda: ["light"])
    lease_seconds: int = Field(default=1800, ge=30, le=86400)


class JobAck(BaseModel):
    node_id: str
    job_id: str
    lease_token: str


class JobFailure(JobAck):
    error: str = Field(min_length=1, max_length=10000)
    retry: bool = True


@router.post("/register")
async def register_node(request: NodeRegistration, _auth=Depends(require_api_key)):
    classes = tuple(c for c in request.classes if c in {"light", "heavy", "music", "gpu"}) or ("light",)
    upsert_node(ComputeNode(request.node_id, request.cpu, request.memory_gb, classes,
                            request.persistent, request.burst, True, request.max_heavy_jobs),
                metadata=request.metadata)
    return {"ok": True, "node_id": request.node_id, "classes": list(classes)}


@router.post("/heartbeat")
async def worker_heartbeat(request: NodeRegistration, _auth=Depends(require_api_key)):
    ok = heartbeat_node(request.node_id, True)
    if not ok:
        # Registration and heartbeat are intentionally convergent.
        await register_node(request, True)
    return {"ok": True, "node_id": request.node_id}


@router.post("/claim")
async def claim(request: ClaimRequest, _auth=Depends(require_api_key)):
    job = queue.claim(request.lease_seconds, worker_id=request.node_id, compute_classes=tuple(request.compute_classes))
    if not job:
        return {"job": None}
    # Never expose internal DB fields unnecessarily, but include the lease token
    # because the worker must prove ownership when acknowledging the job.
    return {"job": job}


@router.post("/heartbeat-job")
async def heartbeat_job(request: JobAck, _auth=Depends(require_api_key)):
    ok = queue.heartbeat(request.job_id, worker_id=request.node_id, lease_token=request.lease_token)
    if not ok:
        raise HTTPException(status_code=409, detail="Job lease is no longer valid")
    return {"ok": True}


@router.post("/complete")
async def complete(request: JobAck, _auth=Depends(require_api_key)):
    job = queue.get(request.job_id)
    if not job or job.get("status") != "running" or job.get("worker_id") != request.node_id or job.get("lease_token") != request.lease_token:
        raise HTTPException(status_code=409, detail="Job lease is no longer valid")
    queue.complete(request.job_id, worker_id=request.node_id, lease_token=request.lease_token)
    return {"ok": True}


@router.post("/fail")
async def fail(request: JobFailure, _auth=Depends(require_api_key)):
    job = queue.get(request.job_id)
    if not job or job.get("status") != "running" or job.get("worker_id") != request.node_id or job.get("lease_token") != request.lease_token:
        raise HTTPException(status_code=409, detail="Job lease is no longer valid")
    queue.fail(request.job_id, request.error, retry=request.retry, worker_id=request.node_id, lease_token=request.lease_token)
    return {"ok": True}


@router.get("")
async def list_workers(_auth=Depends(require_api_key)):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM compute_nodes ORDER BY node_id").fetchall()
    import json
    result=[]
    for row in rows:
        item=dict(row)
        item["classes"]=json.loads(item.pop("classes_json"))
        item["metadata"]=json.loads(item.pop("metadata_json"))
        result.append(item)
    return {"workers": result}


@router.post("/artifact")
async def upload_artifact(node_id: str = Form(...), content_id: str = Form(...), file: UploadFile = File(...), _auth=Depends(require_api_key)):
    """Upload a completed worker artifact to the controller's artifact inbox.

    This is deliberately an explicit transfer step. Production deployments can
    swap the local inbox for object storage without changing the worker lease API.
    """
    if not node_id or not content_id or "/" in content_id or "\\" in content_id or ".." in content_id:
        raise HTTPException(status_code=400, detail="Invalid artifact identifiers")
    safe_name = Path(file.filename or "artifact.bin").name
    if safe_name in {"", ".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid filename")
    root = Path(os.getenv("ACE_ARTIFACT_INBOX", "data/worker_artifacts")) / content_id
    root.mkdir(parents=True, exist_ok=True)
    destination = root / safe_name
    with destination.open("wb") as out:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return {"ok": True, "path": str(destination), "size": destination.stat().st_size}
