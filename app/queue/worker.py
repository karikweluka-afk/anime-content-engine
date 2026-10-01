import asyncio
import logging
from app.queue.queue import JobQueue

log = logging.getLogger(__name__)

class Worker:
    def __init__(self, concurrency=2, queue=None, lease_seconds=1800, heartbeat_seconds=60, recovery_seconds=30, stale_minutes=30, worker_id=None, compute_classes=None):
        self.concurrency = max(1, int(concurrency))
        self.queue = queue or JobQueue()
        self.handlers = {}
        self._stop = asyncio.Event()
        self.lease_seconds = max(30, int(lease_seconds))
        self.heartbeat_seconds = max(5, min(self.lease_seconds // 2, self.lease_seconds - 1))
        self.recovery_seconds = max(5, int(recovery_seconds))
        self.stale_minutes = max(1, int(stale_minutes))
        import os, socket
        self.worker_id = worker_id or f'{socket.gethostname()}-{os.getpid()}'
        self.compute_classes = tuple(compute_classes or ('light','heavy','music','gpu'))
        self._last_recovery = 0
        self._node_registered = False

    def _register_node(self):
        try:
            import os
            from app.infrastructure.compute_pool import ComputeNode, upsert_node, heartbeat_node
            from app.infrastructure.preflight import probe_host
            probe = probe_host()
            classes = tuple(x.strip() for x in os.getenv("COMPUTE_CLASSES", ",".join(self.compute_classes)).split(",") if x.strip())
            node = ComputeNode(self.worker_id, max(1, probe.cpu_count), (probe.memory_mb or 1024) / 1024, classes, persistent=os.getenv("COMPUTE_PERSISTENT", "1") == "1", burst=os.getenv("COMPUTE_BURST", "0") == "1", max_heavy_jobs=1)
            upsert_node(node)
            self._node_registered = True
        except Exception:
            log.exception("Compute-node registration failed; continuing as a local worker")

    def _heartbeat_node(self):
        if not self._node_registered:
            return
        try:
            from app.infrastructure.compute_pool import heartbeat_node
            heartbeat_node(self.worker_id, True)
        except Exception:
            log.exception("Compute-node heartbeat failed")

    def register(self, job_type, handler):
        self.handlers[job_type] = handler

    async def _process(self, job):
        handler = self.handlers.get(job['type'])
        if handler is None:
            token = job.get('lease_token')
            self.queue.fail(job['id'], f"No handler registered for {job['type']}", retry=False, worker_id=(job.get('worker_id') if job.get('worker_id') else None), lease_token=token)
            return
        async def heartbeat_loop():
            while True:
                await asyncio.sleep(self.heartbeat_seconds)
                if not self.queue.heartbeat(job['id'], self.lease_seconds, worker_id=(job.get('worker_id') if job.get('worker_id') else None), lease_token=job.get('lease_token')):
                    return
        hb = asyncio.create_task(heartbeat_loop())
        try:
            await handler(job)
        except asyncio.CancelledError:
            # Leave the lease intact so another worker can recover it after expiry.
            raise
        except Exception as exc:
            log.exception("Job %s failed", job['id'])
            self.queue.fail(job['id'], str(exc), retry=getattr(exc, 'retryable', True), worker_id=(job.get('worker_id') if job.get('worker_id') else None), lease_token=job.get('lease_token'))
        else:
            self.queue.complete(job['id'], worker_id=(job.get('worker_id') if job.get('worker_id') else None), lease_token=job.get('lease_token'))
        finally:
            hb.cancel()
            try:
                await hb
            except asyncio.CancelledError:
                pass

    async def run_once(self):
        job = self.queue.claim(self.lease_seconds, worker_id=self.worker_id, compute_classes=self.compute_classes)
        if not job:
            return False
        await self._process(job)
        return True

    async def _recovery_loop(self):
        while not self._stop.is_set():
            try:
                recovered = self.queue.recover_stale(self.stale_minutes)
                if recovered:
                    log.warning("Recovered %d stale job(s)", recovered)
            except Exception:
                log.exception("Stale-job recovery failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.recovery_seconds)
            except asyncio.TimeoutError:
                pass

    async def run_forever(self, poll_seconds=1.0):
        self._register_node()
        self._heartbeat_node()
        self.queue.recover_stale(self.stale_minutes)
        recovery = asyncio.create_task(self._recovery_loop())
        tasks = set()
        try:
            while not self._stop.is_set() or tasks:
                while not self._stop.is_set() and len(tasks) < self.concurrency:
                    job = self.queue.claim(self.lease_seconds, worker_id=self.worker_id, compute_classes=self.compute_classes)
                    if not job:
                        break
                    tasks.add(asyncio.create_task(self._process(job)))
                self._heartbeat_node()
                if tasks:
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    tasks = pending
                elif not self._stop.is_set():
                    await asyncio.sleep(poll_seconds)
        finally:
            recovery.cancel()
            try:
                await recovery
            except asyncio.CancelledError:
                pass
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    def stop(self):
        self._stop.set()
