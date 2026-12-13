"""Small authenticated client for controller-leased jobs.

This transport deliberately separates job ownership from the worker's local
execution environment. A deployment may use it with a shared database/object
store, or with handlers that are self-contained. It does not silently pretend
that a remote VM can access controller-local SQLite files.
"""
from __future__ import annotations
import asyncio
import os
import socket
from urllib.parse import urlparse
from typing import Awaitable, Callable
import httpx

Handler = Callable[[dict], Awaitable[None]]


class RemoteWorkerAgent:
    def __init__(self, controller_url: str, api_key: str, *, node_id: str | None = None,
                 compute_classes: tuple[str, ...] = ("light",), lease_seconds: int = 1800,
                 poll_seconds: float = 1.0, handlers: dict[str, Handler] | None = None):
        parsed = urlparse(str(controller_url))
        local_hosts = {"localhost", "127.0.0.1", "::1"}
        if (
            parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in local_hosts)
        ) or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Worker controller URL must use HTTPS (HTTP is allowed only for loopback development)")
        self.controller_url = controller_url.rstrip("/")
        self.api_key = api_key
        self.node_id = node_id or f"{socket.gethostname()}-{os.getpid()}"
        self.compute_classes = compute_classes
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.handlers = handlers or {}
        self.stop_event = asyncio.Event()

    def _headers(self):
        return {"X-API-Key": self.api_key}

    async def register(self, *, cpu: float, memory_gb: float, persistent: bool = False, burst: bool = True, max_heavy_jobs: int = 1):
        payload = {"node_id": self.node_id, "cpu": cpu, "memory_gb": memory_gb,
                   "classes": list(self.compute_classes), "persistent": persistent,
                   "burst": burst, "max_heavy_jobs": max_heavy_jobs}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{self.controller_url}/workers/register", json=payload, headers=self._headers())
            r.raise_for_status()

    async def claim(self):
        payload = {"node_id": self.node_id, "compute_classes": list(self.compute_classes), "lease_seconds": self.lease_seconds}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{self.controller_url}/workers/claim", json=payload, headers=self._headers())
            r.raise_for_status()
            return r.json().get("job")

    async def heartbeat(self, job):
        payload = {"node_id": self.node_id, "job_id": job["id"], "lease_token": job["lease_token"]}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{self.controller_url}/workers/heartbeat-job", json=payload, headers=self._headers())
            return r.status_code == 200

    async def upload_artifact(self, job: dict, content_id: str, path: str):
        """Transfer an artifact under the active lease returned by claim()."""
        import pathlib
        p = pathlib.Path(path)
        with p.open("rb") as fh:
            files = {"file": (p.name, fh, "application/octet-stream")}
            data = {
                "node_id": self.node_id,
                "content_id": content_id,
                "job_id": str(job["id"]),
                "lease_token": str(job["lease_token"]),
            }
            async with httpx.AsyncClient(timeout=300) as client:
                r = await client.post(f"{self.controller_url}/workers/artifact", data=data, files=files, headers=self._headers())
                r.raise_for_status()
                return r.json()

    async def finish(self, job, error: str | None = None, retry: bool = True):
        payload = {"node_id": self.node_id, "job_id": job["id"], "lease_token": job["lease_token"]}
        path = "complete" if error is None else "fail"
        if error is not None:
            payload.update({"error": error, "retry": retry})
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{self.controller_url}/workers/{path}", json=payload, headers=self._headers())
            r.raise_for_status()

    async def run(self):
        # Register this node before claiming work so controller health/capacity
        # accounting includes remote workers from their first connection.
        from app.infrastructure.preflight import probe_host
        probe = probe_host()
        await self.register(
            cpu=float(probe.cpu_count),
            memory_gb=float(probe.memory_mb or 1024) / 1024,
            persistent=os.getenv("COMPUTE_PERSISTENT", "0") == "1",
            burst=os.getenv("COMPUTE_BURST", "1") == "1",
            max_heavy_jobs=int(os.getenv("MAX_HEAVY_JOBS", "1")),
        )
        last_heartbeat = asyncio.get_running_loop().time()
        while not self.stop_event.is_set():
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= max(15, self.lease_seconds // 3):
                await self.register(
                    cpu=float(probe.cpu_count),
                    memory_gb=float(probe.memory_mb or 1024) / 1024,
                    persistent=os.getenv("COMPUTE_PERSISTENT", "0") == "1",
                    burst=os.getenv("COMPUTE_BURST", "1") == "1",
                    max_heavy_jobs=int(os.getenv("MAX_HEAVY_JOBS", "1")),
                )
                last_heartbeat = now
            job = await self.claim()
            if not job:
                await asyncio.sleep(self.poll_seconds)
                continue
            handler = self.handlers.get(job["type"])
            if handler is None:
                await self.finish(job, f"Remote worker has no handler for {job['type']}", retry=False)
                continue
            hb = asyncio.create_task(self._heartbeat_loop(job))
            try:
                await handler(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.finish(job, str(exc), retry=True)
            else:
                await self.finish(job)
            finally:
                hb.cancel()
                try:
                    await hb
                except asyncio.CancelledError:
                    pass

    async def _heartbeat_loop(self, job):
        interval = max(5, self.lease_seconds // 3)
        while True:
            await asyncio.sleep(interval)
            if not await self.heartbeat(job):
                return

    def stop(self):
        self.stop_event.set()
