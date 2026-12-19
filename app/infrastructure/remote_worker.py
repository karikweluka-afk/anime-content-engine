"""Authenticated worker client for controller-leased jobs.

The worker has no controller database access. Every artifact transfer and
acknowledgement is bound to the exact active lease.
"""
from __future__ import annotations

import asyncio
import os
import socket
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import quote, urlparse

import httpx

Handler = Callable[[dict], Awaitable[dict | None]]


class LeaseLost(RuntimeError):
    pass


class RemoteWorkerAgent:
    def __init__(
        self, controller_url: str, api_key: str, *, node_id: str | None = None,
        compute_classes: tuple[str, ...] = ("light",), lease_seconds: int = 1800,
        poll_seconds: float = 2.0, handlers: dict[str, Handler] | None = None,
        work_dir: str | Path = "data/render-worker",
    ):
        parsed = urlparse(str(controller_url))
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            parsed.scheme != "https" and not (parsed.scheme == "http" and loopback)
        ) or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Controller URL must use HTTPS (HTTP is allowed only on loopback)")
        classes = tuple(dict.fromkeys(str(x).strip().lower() for x in compute_classes if str(x).strip()))
        allowed = {"light", "heavy", "music", "gpu"}
        if not classes or not set(classes).issubset(allowed):
            raise ValueError("Invalid worker compute classes")
        if not 30 <= int(lease_seconds) <= 86400:
            raise ValueError("lease_seconds must be between 30 and 86400")
        self.controller_url = controller_url.rstrip("/")
        self.api_key = api_key
        self.node_id = node_id or f"{socket.gethostname()}-{os.getpid()}"
        self.compute_classes = classes
        self.lease_seconds = int(lease_seconds)
        self.poll_seconds = max(0.25, float(poll_seconds))
        self.handlers = handlers or {}
        self.work_dir = Path(work_dir).resolve()
        self.stop_event = asyncio.Event()
        self._client: httpx.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key}

    async def _request(self, method: str, path: str, **kwargs):
        if self._client is None:
            raise RuntimeError("Worker HTTP client is not running")
        response = await self._client.request(method, f"{self.controller_url}{path}", **kwargs)
        response.raise_for_status()
        return response

    async def register(self) -> None:
        from app.infrastructure.preflight import probe_host
        probe = probe_host()
        payload = {
            "node_id": self.node_id,
            "cpu": float(probe.cpu_count),
            "memory_gb": float(probe.memory_mb or 1024) / 1024,
            "classes": list(self.compute_classes),
            "persistent": os.getenv("COMPUTE_PERSISTENT", "0") == "1",
            "burst": os.getenv("COMPUTE_BURST", "1") == "1",
            "max_heavy_jobs": max(1, int(os.getenv("MAX_HEAVY_JOBS", "1"))),
            "metadata": {"runtime": "remote-worker-v2"},
        }
        await self._request("POST", "/workers/register", json=payload, headers=self._headers())

    async def claim(self) -> dict | None:
        payload = {
            "node_id": self.node_id,
            "compute_classes": list(self.compute_classes),
            "lease_seconds": self.lease_seconds,
        }
        response = await self._request("POST", "/workers/claim", json=payload, headers=self._headers())
        return response.json().get("job")

    async def heartbeat(self, job: dict) -> bool:
        payload = {
            "node_id": self.node_id, "job_id": job["id"],
            "lease_token": job["lease_token"],
        }
        try:
            await self._request("POST", "/workers/heartbeat-job", json=payload, headers=self._headers())
            return True
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                return False
            raise

    async def download_artifact(self, job: dict, filename: str, destination: str | Path) -> Path:
        name = Path(filename).name
        if name != filename or name in {"", ".", ".."} or "/" in name or "\\" in name:
            raise ValueError("Invalid artifact filename")
        path = f"/workers/artifact/{quote(str(job['id']), safe='')}/{quote(name, safe='')}"
        headers = {
            **self._headers(),
            "X-Worker-Node": self.node_id,
            "X-Worker-Lease": str(job["lease_token"]),
        }
        target = Path(destination).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{os.getpid()}.part")
        try:
            async with self._client.stream("GET", f"{self.controller_url}{path}", headers=headers) as response:
                response.raise_for_status()
                with temporary.open("xb") as stream:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        stream.write(chunk)
                    stream.flush()
                    os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target

    async def upload_artifact(self, job: dict, content_id: str, path: str | Path) -> dict:
        source = Path(path).resolve(strict=True)
        data = {
            "node_id": self.node_id,
            "content_id": content_id,
            "job_id": str(job["id"]),
            "lease_token": str(job["lease_token"]),
        }
        with source.open("rb") as stream:
            files = {"file": (source.name, stream, "application/octet-stream")}
            response = await self._request(
                "POST", "/workers/artifact", data=data, files=files,
                headers=self._headers(),
            )
        return response.json()

    async def finish(self, job: dict, *, error: str | None = None,
                     retry: bool = True, result: dict | None = None) -> None:
        payload = {
            "node_id": self.node_id, "job_id": job["id"],
            "lease_token": job["lease_token"],
        }
        path = "/workers/complete"
        if error is not None:
            path = "/workers/fail"
            payload.update({"error": str(error)[:10000], "retry": bool(retry)})
        elif result is not None:
            payload["result"] = result
        await self._request("POST", path, json=payload, headers=self._headers())

    async def _heartbeat_loop(self, job: dict, lost: asyncio.Event) -> None:
        interval = max(5, min(60, self.lease_seconds // 3))
        while not self.stop_event.is_set():
            await asyncio.sleep(interval)
            try:
                if not await self.heartbeat(job):
                    lost.set()
                    return
            except Exception:
                # A transient network error is not proof that the lease is lost.
                # The controller lease expiry remains the ultimate authority.
                continue

    async def _run_job(self, job: dict) -> None:
        handler = self.handlers.get(job.get("type"))
        if handler is None:
            await self.finish(job, error=f"No handler registered for {job.get('type')}", retry=False)
            return
        lost = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat_loop(job, lost))
        task = asyncio.create_task(handler(job))
        lease_lost_waiter = asyncio.create_task(lost.wait())
        try:
            done, _ = await asyncio.wait(
                {task, lease_lost_waiter}, return_when=asyncio.FIRST_COMPLETED
            )
            if lease_lost_waiter in done and lost.is_set():
                task.cancel()
                raise LeaseLost("Controller lease was lost while rendering")
            result = await task
            if lost.is_set():
                raise LeaseLost("Controller lease expired before job completion")
            await self.finish(job, result=result if isinstance(result, dict) else None)
        except asyncio.CancelledError:
            task.cancel()
            raise
        except LeaseLost:
            # Never acknowledge a job after lease loss. The controller recovers it.
            return
        except Exception as exc:
            try:
                await self.finish(job, error=str(exc), retry=True)
            except httpx.HTTPStatusError:
                # A stale lease must not be acknowledged by this worker.
                pass
        finally:
            heartbeat.cancel()
            if not task.done():
                task.cancel()
            await asyncio.gather(heartbeat, lease_lost_waiter, task, return_exceptions=True)

    async def run(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        timeout = httpx.Timeout(connect=20, read=300, write=300, pool=20)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            self._client = client
            await self.register()
            last_registration = asyncio.get_running_loop().time()
            while not self.stop_event.is_set():
                try:
                    now = asyncio.get_running_loop().time()
                    if now - last_registration >= 30:
                        await self.register()
                        last_registration = now
                    job = await self.claim()
                    if job is None:
                        await asyncio.sleep(self.poll_seconds)
                        continue
                    await self._run_job(job)
                except asyncio.CancelledError:
                    raise
                except (httpx.HTTPError, OSError):
                    await asyncio.sleep(min(30, self.poll_seconds * 5))
            self._client = None

    def stop(self) -> None:
        self.stop_event.set()
