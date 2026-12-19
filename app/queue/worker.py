import asyncio
import logging
from app.queue.queue import JobQueue

log = logging.getLogger(__name__)


PROGRESS_NOTIFICATION_JOB_TYPES = {
    "produce_short", "produce_music", "produce_animated_comedy",
    "generate_animated_episode", "publish_youtube", "compile_monthly_music_mix",
    "collect_analytics", "analyze_performance",
}


class Worker:
    def __init__(self, concurrency=2, queue=None, lease_seconds=1800, heartbeat_seconds=60, recovery_seconds=30, stale_minutes=30, worker_id=None, compute_classes=None, notifier=None):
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
        self.compute_classes = tuple(compute_classes or ('light', 'music'))
        self._last_recovery = 0
        self._node_registered = False
        if notifier is None:
            try:
                from app.notifications.email import EmailNotifier
                notifier = EmailNotifier.from_env()
            except Exception:
                log.exception("Could not initialize email notifications")
                notifier = None
        self.notifier = notifier

    async def notify_configuration_changes(self):
        """Notify only when safe runtime/config fingerprints change after first boot."""
        import hashlib
        import json
        import os
        from pathlib import Path
        from app.database.database import connect, PROJECT_ROOT

        safe_keys = (
            "APP_VERSION", "MUSIC_ENABLED", "ANIMATED_SHORTS_ENABLED",
            "EMAIL_NOTIFICATIONS_ENABLED", "EMAIL_NOTIFICATION_EVENTS",
            "EMAIL_SMTP_HOST", "EMAIL_FROM", "EMAIL_TO",
            "ALLOW_PAID_PROVIDERS", "WORKER_CONCURRENCY", "YOUTUBE_CHANNEL_ID",
            "RELEASE_POLL_SECONDS", "PLANNER_POLL_SECONDS", "MUSIC_POLL_SECONDS",
            "MUSIC_BATCH_LIMIT", "MUSIC_MIX_TARGET_SECONDS", "MUSIC_MIX_GENRES",
            "ANIMATED_SHORTS_POLL_SECONDS", "ANALYTICS_POLL_SECONDS",
            "ANALYTICS_DETAIL_VIDEO_LIMIT",
            "YOUTUBE_REPORTING_ENABLED", "FEEDBACK_MIN_SAMPLES", "FEEDBACK_MIN_CONFIDENCE",
            "FREE_PROVIDER_DAILY_REQUEST_LIMIT", "OLLAMA_ENABLED",
            "GEMINI_FREE_TIER_CONFIRMED", "GROQ_FREE_TIER_CONFIRMED", "OPENROUTER_FREE_TIER_CONFIRMED",
        )
        snapshot = {key: os.getenv(key, "") for key in safe_keys}
        for relative in (
            "config/providers.yaml", "config/releases.yaml", "config/content.yaml",
            "config/channels.yaml", "config/animation.yaml", "config/music.yaml",
            "config/resources.yaml", "docs/dead-server-creative-bible.md",
        ):
            path = PROJECT_ROOT / relative
            try:
                snapshot[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                snapshot[relative] = "missing"
        encoded = json.dumps(snapshot, sort_keys=True)
        fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        with connect() as conn:
            row = conn.execute("SELECT state_json FROM monitor_state WHERE adapter_id='runtime-config'").fetchone()
            previous = json.loads(row["state_json"]) if row else None
            if previous is None:
                conn.execute(
                    "INSERT INTO monitor_state(adapter_id,state_json,updated_at) VALUES(?,?,datetime('now'))",
                    ("runtime-config", json.dumps({"fingerprint": fingerprint, "snapshot": snapshot}, sort_keys=True)),
                )
                return
            if previous.get("fingerprint") == fingerprint:
                return
            old_snapshot = previous.get("snapshot", {})
            changed = sorted(key for key in set(old_snapshot) | set(snapshot) if old_snapshot.get(key) != snapshot.get(key))
            conn.execute(
                "UPDATE monitor_state SET state_json=?,updated_at=datetime('now') WHERE adapter_id='runtime-config'",
                (json.dumps({"fingerprint": fingerprint, "snapshot": snapshot}, sort_keys=True),),
            )
        await self._notify("config_changed", "Runtime configuration changed",
                           "Changed settings/files: " + ", ".join(changed))

    async def notify_monetization_milestones(self):
        """Email a concise snapshot when operator-attested YouTube milestones change.

        The snapshot is committed only after the notification adapter accepts the
        message, so disabled or temporarily unavailable SMTP does not consume an
        update that should be delivered on the next worker start.
        """
        import json
        from app.animation.comedy_series import monetization_milestone_status
        from app.database.database import connect

        status = monetization_milestone_status()
        snapshot = {
            "enabled": bool(status["enabled"]),
            "checks": status["checks"],
            "metrics": status["metrics"],
        }
        encoded = json.dumps(snapshot, sort_keys=True)
        with connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM monitor_state WHERE adapter_id='monetization-milestones'"
            ).fetchone()
            try:
                previous = json.loads(row["state_json"]) if row else None
            except (TypeError, ValueError):
                previous = None
        if previous == snapshot:
            return False

        metrics = status["metrics"]
        thresholds = status["thresholds"]
        checks = status["checks"]
        missing = [name.replace("_", " ") for name, passed in checks.items() if not passed]
        lines = [
            f"Production gate: {'SATISFIED' if status['enabled'] else 'BLOCKED'}",
            f"Subscribers: {metrics['subscribers']:,} / {thresholds['subscribers']:,}",
            f"Qualified public watch hours (365 days): {metrics['qualified_watch_hours_365d']:,} / {thresholds['qualified_watch_hours_365d']:,}",
            f"Qualified Shorts views (90 days): {metrics['qualified_shorts_views_90d']:,} / {thresholds['qualified_shorts_views_90d']:,}",
            f"Ad-revenue YPP approval: {'yes' if checks['ypp_ad_revenue_approved'] else 'no'}",
            f"Shorts ads module accepted: {'yes' if checks['shorts_ads_module_accepted'] else 'no'}",
            f"Approval evidence reference supplied: {'yes' if checks['evidence_reference_present'] else 'no'}",
            "Metrics/approval are operator-attested from YouTube Studio; the application does not independently verify them.",
        ]
        if missing:
            lines.append("Outstanding requirements: " + ", ".join(missing))
            lines.append("Animated production remains blocked.")
        else:
            lines.append("Milestones are satisfied, but production remains opt-in: ANIMATED_SHORTS_ENABLED=1 is still required.")
            lines.append("Human rights, copyright, policy and editorial review remain mandatory.")
        sent = await self._notify(
            "monetization_milestone_changed",
            "YouTube monetization milestone update",
            "\n".join(lines),
        )
        if not sent:
            return False
        with connect() as conn:
            conn.execute(
                """INSERT INTO monitor_state(adapter_id,state_json,updated_at)
                   VALUES(?,?,datetime('now'))
                   ON CONFLICT(adapter_id) DO UPDATE SET
                   state_json=excluded.state_json,updated_at=excluded.updated_at""",
                ("monetization-milestones", encoded),
            )
        return True

    async def _notify(self, event, subject, details):
        if self.notifier is None:
            return False
        try:
            result = await asyncio.to_thread(self.notifier.send, event, subject, details)
            return result is not False
        except Exception:
            # Notification transport failures must never fail or retry production jobs.
            log.exception("Email notification failed for event %s", event)
            return False

    def _register_node(self):
        try:
            import os
            from app.infrastructure.compute_pool import ComputeNode, upsert_node
            from app.infrastructure.preflight import probe_host
            probe = probe_host()
            # Local worker capabilities are constructor-controlled; remote-worker environment variables must not widen Oracle capacity.
            classes = self.compute_classes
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
            error = f"No handler registered for {job['type']}"
            self.queue.fail(job['id'], error, retry=False, worker_id=job.get('worker_id'), lease_token=job.get('lease_token'))
            await self._notify("job_failed", f"Job failed: {job['type']}",
                               f"Job ID: {job['id']}\nType: {job['type']}\nStatus: failed\nError: {error}")
            return

        notify_progress = job["type"] in PROGRESS_NOTIFICATION_JOB_TYPES
        if notify_progress:
            await self._notify("job_started", f"Job started: {job['type']}",
                               f"Job ID: {job['id']}\nType: {job['type']}\nAttempt: {job.get('attempts', 1)} of {job.get('max_attempts', 1)}")

        async def heartbeat_loop():
            while True:
                await asyncio.sleep(self.heartbeat_seconds)
                if not self.queue.heartbeat(job['id'], self.lease_seconds, worker_id=job.get('worker_id'), lease_token=job.get('lease_token')):
                    return

        hb = asyncio.create_task(heartbeat_loop())
        try:
            await handler(job)
        except asyncio.CancelledError:
            # Leave the lease intact so another worker can recover it after expiry.
            raise
        except Exception as exc:
            log.exception("Job %s failed", job['id'])
            self.queue.fail(job['id'], str(exc), retry=getattr(exc, 'retryable', True), worker_id=job.get('worker_id'), lease_token=job.get('lease_token'))
            state = self.queue.get(job['id']) or {}
            status = state.get("status", "unknown")
            await self._notify("job_failed", f"Job {status}: {job['type']}",
                               f"Job ID: {job['id']}\nType: {job['type']}\nStatus: {status}\nAttempt: {job.get('attempts', 1)} of {job.get('max_attempts', 1)}\nError: {str(exc)[:2000]}")
        else:
            self.queue.complete(job['id'], worker_id=job.get('worker_id'), lease_token=job.get('lease_token'))
            if notify_progress:
                await self._notify("job_completed", f"Job completed: {job['type']}",
                                   f"Job ID: {job['id']}\nType: {job['type']}\nStatus: completed")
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
                    await self._notify("job_recovered", "Stale jobs recovered",
                                       f"Recovered jobs: {recovered}")
            except Exception:
                log.exception("Stale-job recovery failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.recovery_seconds)
            except asyncio.TimeoutError:
                pass

    async def run_forever(self, poll_seconds=1.0):
        self._register_node()
        self._heartbeat_node()
        recovered = self.queue.recover_stale(self.stale_minutes)
        await self._notify("service_started", "Worker started",
                           f"Worker ID: {self.worker_id}\nConcurrency: {self.concurrency}\nCompute classes: {', '.join(self.compute_classes)}\nRecovered stale jobs at startup: {recovered}")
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
