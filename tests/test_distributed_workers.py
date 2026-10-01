import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.database import database
from app.queue.queue import JobQueue


def setup_db(tmp_path, monkeypatch):
    db = tmp_path / 'distributed.sqlite3'
    monkeypatch.setenv('ACE_DB_PATH', str(db))
    database.DEFAULT_DB = db
    database.initialize(db)
    return db


def test_claimed_job_has_lease_token_and_foreign_worker_cannot_complete(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    q = JobQueue()
    jid = q.enqueue('x', {}, compute_class='heavy', idempotency_key='x:1')
    job = q.claim(worker_id='worker-a', compute_classes=('heavy',))
    assert job['id'] == jid and job['lease_token']
    q.complete(jid, worker_id='worker-b', lease_token=job['lease_token'])
    assert q.get(jid)['status'] == 'running'
    q.complete(jid, worker_id='worker-a', lease_token=job['lease_token'])
    assert q.get(jid)['status'] == 'completed'


def test_worker_api_claim_heartbeat_and_completion(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    from app.main import app
    q = JobQueue()
    jid = q.enqueue('x', {'v': 1}, compute_class='heavy', idempotency_key='api:x')
    with TestClient(app) as client:
        headers = {'X-API-Key': 'secret'}
        reg = client.post('/workers/register', headers=headers, json={
            'node_id': 'remote-a', 'cpu': 2, 'memory_gb': 8,
            'classes': ['heavy'], 'persistent': False, 'burst': True,
        })
        assert reg.status_code == 200
        claimed = client.post('/workers/claim', headers=headers, json={
            'node_id': 'remote-a', 'compute_classes': ['heavy'], 'lease_seconds': 120,
        })
        assert claimed.status_code == 200
        job = claimed.json()['job']
        assert job['id'] == jid and job['lease_token']
        hb = client.post('/workers/heartbeat-job', headers=headers, json={
            'node_id': 'remote-a', 'job_id': jid, 'lease_token': job['lease_token'],
        })
        assert hb.status_code == 200
        done = client.post('/workers/complete', headers=headers, json={
            'node_id': 'remote-a', 'job_id': jid, 'lease_token': job['lease_token'],
        })
        assert done.status_code == 200
    assert q.get(jid)['status'] == 'completed'


def test_worker_artifact_upload_is_path_safe(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    inbox = tmp_path / 'inbox'
    monkeypatch.setenv('ACE_ARTIFACT_INBOX', str(inbox))
    from app.main import app
    with TestClient(app) as client:
        r = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
                        data={'node_id': 'remote-a', 'content_id': 'music-safe'},
                        files={'file': ('video.mp4', b'abc123', 'video/mp4')})
        assert r.status_code == 200
        path = Path(r.json()['path'])
        assert path.read_bytes() == b'abc123'
        bad = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
                          data={'node_id': 'remote-a', 'content_id': '../escape'},
                          files={'file': ('video.mp4', b'bad', 'video/mp4')})
        assert bad.status_code == 400
