import asyncio
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from app.database.database import initialize, connect
import app.database.database as database
from app.queue.queue import JobQueue
from app.queue.worker import Worker
from app.scheduler.scheduler import Scheduler


def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / 'engine.db'
    monkeypatch.setattr(database, 'DEFAULT_DB', path)
    initialize(path)
    return path


def test_idempotent_enqueue_returns_same_job(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    q = JobQueue()
    a = q.enqueue('x', {'n': 1}, idempotency_key='release:abc')
    b = q.enqueue('x', {'n': 2}, idempotency_key='release:abc')
    assert a == b
    with connect(path) as conn:
        assert conn.execute('SELECT COUNT(*) n FROM jobs').fetchone()['n'] == 1


def test_idempotency_survives_concurrent_enqueue(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    q = JobQueue()
    import concurrent.futures
    def put(i):
        return q.enqueue('x', {'i': i}, idempotency_key='same-key')
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        ids = list(ex.map(put, range(50)))
    assert len(set(ids)) == 1
    with connect(path) as conn:
        assert conn.execute('SELECT COUNT(*) n FROM jobs').fetchone()['n'] == 1


def test_stale_recovery_requeues_expired_lease(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    q = JobQueue()
    jid = q.enqueue('x', {})
    job = q.claim(lease_seconds=30)
    assert job['id'] == jid
    with connect(path) as conn:
        old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        conn.execute('UPDATE jobs SET lease_until=?, heartbeat_at=? WHERE id=?', (old, old, jid))
    assert q.recover_stale(30) == 1
    assert q.get(jid)['status'] == 'pending'


def test_scheduler_does_not_duplicate_occurrence(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    s = Scheduler()
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    s.register_interval('one', 'x', {'a': 1}, 3600, start_at=past)
    first = s.run_due(limit=10)
    second = s.run_due(limit=10)
    assert len(first) == 1
    assert second == []
    with connect(path) as conn:
        assert conn.execute('SELECT COUNT(*) n FROM jobs').fetchone()['n'] == 1


def test_worker_recovers_job_after_handler_crash(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    q = JobQueue()
    jid = q.enqueue('x', {}, max_attempts=2)
    async def handler(job):
        raise RuntimeError('boom')
    w = Worker(concurrency=1, queue=q, recovery_seconds=5)
    w.register('x', handler)
    asyncio.run(w.run_once())
    assert q.get(jid)['status'] == 'pending'


def test_health_reports_database_and_jobs(tmp_path, monkeypatch):
    path = fresh_db(tmp_path, monkeypatch)
    q = JobQueue(); q.enqueue('x', {})
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        response = client.get('/health')
    assert response.status_code == 200
    body = response.json()
    assert body['database'] == 'ok'
    assert body['jobs']['pending'] == 1
