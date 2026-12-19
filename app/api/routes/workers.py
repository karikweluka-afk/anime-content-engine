"""Authenticated control-plane API for distributed workers.

Workers do not share the controller's SQLite file. They lease jobs through this
API and acknowledge them with the lease token, preventing stale/foreign workers
from completing somebody else's job.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Header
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
    result: dict = Field(default_factory=dict)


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
    with connect() as conn:
        node = conn.execute(
            "SELECT classes_json,healthy FROM compute_nodes WHERE node_id=?",
            (request.node_id,),
        ).fetchone()
    if not node or not node["healthy"]:
        raise HTTPException(status_code=403, detail="Worker node is not registered or healthy")

    allowed_classes = {"light", "heavy", "music", "gpu"}
    requested_classes = set(request.compute_classes)
    if not requested_classes or not requested_classes.issubset(allowed_classes):
        raise HTTPException(status_code=400, detail="Invalid compute class request")
    try:
        registered_classes = set(json.loads(node["classes_json"] or "[]"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=403, detail="Worker registration has invalid compute classes")
    if not requested_classes.issubset(registered_classes):
        raise HTTPException(status_code=403, detail="Worker cannot claim unregistered compute classes")

    job = queue.claim(
        request.lease_seconds, worker_id=request.node_id,
        compute_classes=tuple(sorted(requested_classes)),
    )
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
    """Commit worker completion and its next workflow stage atomically."""
    from app.queue.queue import utcnow
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM jobs WHERE id=? AND status='running' AND worker_id=? AND lease_token=? AND lease_until>?",
            (request.job_id, request.node_id, request.lease_token, utcnow()),
        ).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Job lease is no longer valid")
        payload = json.loads(row["payload_json"] or "{}")
        result = request.result or {}
        if row["type"] in {"render_short", "render_animation"}:
            content_id = str(payload.get("content_id") or "")
            contract_key = "render_contract" if row["type"] == "render_short" else "animation_contract"
            contract = payload.get(contract_key)
            artifact = result.get("artifact")
            checksum = result.get("output_sha256")
            if not content_id or not isinstance(contract, dict) or not isinstance(artifact, str):
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=422, detail="Render completion is missing its contract or artifact")
            if artifact != contract.get("output_name") or not isinstance(checksum, str) or len(checksum) != 64:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=422, detail="Render completion metadata is invalid")
            try:
                reported_size = int(result.get("size_bytes", -1))
            except (TypeError, ValueError):
                reported_size = -1
            if reported_size <= 0:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=422, detail="Render completion size is invalid")
            artifact_root = Path(os.getenv("ACE_ARTIFACT_INBOX", "data/worker_artifacts")).resolve()
            artifact_path = (artifact_root / content_id / "renders" / request.job_id / artifact).resolve()
            if artifact_root not in artifact_path.parents or not artifact_path.is_file():
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="Uploaded render artifact is missing")
            if artifact_path.stat().st_size != reported_size:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="Uploaded render artifact size mismatch")
            import hashlib
            digest = hashlib.sha256()
            with artifact_path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != checksum:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="Uploaded render artifact checksum mismatch")
            finalize_payload = {
                "content_id": content_id, "render_job_id": request.job_id,
                "render_result": {"artifact": artifact, "output_sha256": checksum, "size_bytes": int(result.get("size_bytes", -1))},
            }
            queue.enqueue_conn(
                conn, "finalize_render", finalize_payload, priority=62,
                idempotency_key=f"finalize:render:{request.job_id}", compute_class="light",
            )
        cur = conn.execute(
            """UPDATE jobs SET status='completed',completed_at=?,error=NULL,next_run_at=NULL,
               lease_until=NULL,heartbeat_at=NULL,worker_id=NULL,lease_token=NULL
               WHERE id=? AND status='running' AND worker_id=? AND lease_token=?""",
            (utcnow(), request.job_id, request.node_id, request.lease_token),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Lease changed before completion committed")
        conn.execute("COMMIT")
    return {"ok": True}


@router.post("/fail")
async def fail(request: JobFailure, _auth=Depends(require_api_key)):
    job = queue.get(request.job_id)
    if not job or job.get("status") != "running" or job.get("worker_id") != request.node_id or job.get("lease_token") != request.lease_token:
        raise HTTPException(status_code=409, detail="Job lease is no longer valid")
    if not queue.fail(request.job_id, request.error, retry=request.retry, worker_id=request.node_id, lease_token=request.lease_token):
        raise HTTPException(status_code=409, detail="Job lease changed before failure was committed")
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


@router.get("/artifact/{job_id}/{filename}")
async def download_artifact(
    job_id: str, filename: str,
    node_id: str = Header(..., alias="X-Worker-Node"),
    lease_token: str = Header(..., alias="X-Worker-Lease"),
    _auth=Depends(require_api_key),
):
    """Download only an input explicitly named by the currently leased render job."""
    from fastapi.responses import FileResponse
    name = Path(filename).name
    if name != filename or name in {"", ".", ".."} or "/" in name or "\\\\" in name:
        raise HTTPException(status_code=400, detail="Invalid artifact filename")
    with connect() as conn:
        row = conn.execute(
            """SELECT type,status,worker_id,lease_token,lease_until,payload_json
               FROM jobs WHERE id=?""", (job_id,)
        ).fetchone()
        node = conn.execute(
            "SELECT 1 FROM compute_nodes WHERE node_id=? AND healthy=1", (node_id,)
        ).fetchone()
    if not node or not row or row["type"] not in {"render_short", "render_animation"} or row["status"] != "running":
        raise HTTPException(status_code=409, detail="No active render lease")
    if row["worker_id"] != node_id or row["lease_token"] != lease_token or row["lease_until"] <= datetime.now(timezone.utc).isoformat():
        raise HTTPException(status_code=409, detail="Render lease is no longer valid")
    try:
        payload = json.loads(row["payload_json"] or "{}")
        contract = payload["render_contract"] if row["type"] == "render_short" else payload["animation_contract"]
        content_id = str(payload["content_id"])
        allowed = {contract["audio_name"]}
        if row["type"] == "render_short":
            allowed.update(contract["visual_names"])
        else:
            allowed.add(contract["scenes_name"])
        if contract.get("subtitle_name"):
            allowed.add(contract["subtitle_name"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=409, detail="Render job contract is invalid")
    if name not in allowed:
        raise HTTPException(status_code=403, detail="Artifact is not an input to this render job")
    inbox = Path(os.getenv("ACE_ARTIFACT_INBOX", "data/worker_artifacts")).resolve()
    target = (inbox / content_id / "inputs" / name).resolve()
    if inbox not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Render input not found")
    return FileResponse(target, filename=name, media_type="application/octet-stream")


@router.post("/artifact")
async def upload_artifact(
    node_id: str = Form(...), content_id: str = Form(...),
    job_id: str = Form(...), lease_token: str = Form(...),
    file: UploadFile = File(...), _auth=Depends(require_api_key),
):
    """Upload an artifact only under the active job lease that authorized it."""
    if not node_id or not content_id or "/" in content_id or "\\" in content_id or ".." in content_id:
        raise HTTPException(status_code=400, detail="Invalid artifact identifiers")
    with connect() as conn:
        registered = conn.execute(
            "SELECT 1 FROM compute_nodes WHERE node_id=? AND healthy=1", (node_id,)
        ).fetchone()
        job = conn.execute(
            """SELECT type,status,worker_id,lease_token,lease_until,payload_json FROM jobs
               WHERE id=? AND lease_until>?""",
            (job_id, datetime.now(timezone.utc).isoformat()),
        ).fetchone()
    if not registered:
        raise HTTPException(status_code=403, detail="Worker node is not registered or healthy")
    if (
        not job or job["status"] != "running" or job["worker_id"] != node_id
        or job["lease_token"] != lease_token
    ):
        raise HTTPException(status_code=409, detail="Artifact upload requires the active job lease")
    try:
        job_payload = json.loads(job["payload_json"] or "{}")
    except (TypeError, ValueError):
        raise HTTPException(status_code=409, detail="Job payload is invalid")
    if str(job_payload.get("content_id") or "") != content_id:
        raise HTTPException(status_code=403, detail="Artifact content does not match the leased job")

    safe_name = Path(file.filename or "artifact.bin").name
    if safe_name in {"", ".", ".."} or safe_name != file.filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    contract = job_payload.get("render_contract") or job_payload.get("animation_contract")
    if not contract or contract.get("output_name") != safe_name:
        raise HTTPException(status_code=403, detail="Filename is not the output declared by this render job")
    if job["type"] not in {"render_short", "render_animation"}:
        raise HTTPException(status_code=403, detail="Only render jobs may upload render artifacts")
    try:
        max_bytes = int(os.getenv("ACE_MAX_ARTIFACT_BYTES", str(512 * 1024 * 1024)))
    except (TypeError, ValueError):
        max_bytes = 512 * 1024 * 1024
    max_bytes = max(1, min(max_bytes, 2 * 1024 * 1024 * 1024))

    inbox = Path(os.getenv("ACE_ARTIFACT_INBOX", "data/worker_artifacts")).resolve()
    root = (inbox / content_id / "renders" / job_id).resolve()
    if inbox not in root.parents:
        raise HTTPException(status_code=400, detail="Artifact path escapes the configured inbox")
    root.mkdir(parents=True, exist_ok=True)
    destination = root / safe_name
    if destination.exists():
        raise HTTPException(status_code=409, detail="Render artifact already exists; outputs are immutable")
    temporary = root / f".{safe_name}.{__import__('uuid').uuid4().hex}.part"
    total = 0
    try:
        with temporary.open("xb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=413, detail=f"Artifact exceeds the {max_bytes}-byte upload limit")
                out.write(chunk)
        try:
            os.link(temporary, destination)
        except FileExistsError:
            raise HTTPException(status_code=409, detail="Render artifact already exists; outputs are immutable")
        temporary.unlink(missing_ok=True)
    finally:
        temporary.unlink(missing_ok=True)
        await file.close()
    return {"ok": True, "path": str(destination), "size": total}
