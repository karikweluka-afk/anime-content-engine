import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.database import database
from app.queue.queue import JobQueue


def render_payload(content_id, output_name="video.mp4"):
    return {"content_id": content_id, "render_contract": {
        "audio_name": "audio.wav", "visual_names": ["visual.png"],
        "output_name": output_name,
    }}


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
    assert q.complete(jid, worker_id='worker-b', lease_token=job['lease_token']) is False
    assert q.get(jid)['status'] == 'running'
    assert q.complete(jid, worker_id='worker-a', lease_token=job['lease_token']) is True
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
    q = JobQueue()
    job_id = q.enqueue('render_short', render_payload('music-safe'), compute_class='heavy')
    with TestClient(app) as client:
        registered = client.post('/workers/register', headers={'X-API-Key': 'secret'}, json={
            'node_id': 'remote-a', 'cpu': 2, 'memory_gb': 8, 'classes': ['heavy'],
        })
        assert registered.status_code == 200
        job = q.claim(worker_id='remote-a', compute_classes=('heavy',))
        assert job['id'] == job_id
        r = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
                        data={'node_id': 'remote-a', 'content_id': 'music-safe',
                              'job_id': job_id, 'lease_token': job['lease_token']},
                        files={'file': ('video.mp4', b'abc123', 'video/mp4')})
        assert r.status_code == 200
        path = Path(r.json()['path'])
        assert path.read_bytes() == b'abc123'
        bad = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
                          data={'node_id': 'remote-a', 'content_id': '../escape',
                                'job_id': job_id, 'lease_token': job['lease_token']},
                          files={'file': ('video.mp4', b'bad', 'video/mp4')})
        assert bad.status_code == 400

def test_worker_artifact_upload_enforces_size_limit_and_cleans_partial_file(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    monkeypatch.setenv('ACE_MAX_ARTIFACT_BYTES', '4')
    monkeypatch.setenv('ACE_ARTIFACT_INBOX', str(tmp_path / 'limited-inbox'))
    from app.main import app
    q = JobQueue()
    job_id = q.enqueue('render_short', render_payload('music-safe', 'large.mp4'), compute_class='heavy')
    with TestClient(app) as client:
        client.post('/workers/register', headers={'X-API-Key': 'secret'}, json={
            'node_id': 'remote-b', 'cpu': 2, 'memory_gb': 8, 'classes': ['heavy'],
        })
        job = q.claim(worker_id='remote-b', compute_classes=('heavy',))
        response = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
                               data={'node_id': 'remote-b', 'content_id': 'music-safe',
                                     'job_id': job_id, 'lease_token': job['lease_token']},
                               files={'file': ('large.mp4', b'12345', 'video/mp4')})
        assert response.status_code == 413
    assert not list((tmp_path / 'limited-inbox').rglob('*.part'))

def test_stale_worker_failure_ack_is_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    q = JobQueue()
    jid = q.enqueue('x', {}, max_attempts=2)
    job = q.claim(worker_id='worker-a')
    assert q.fail(jid, 'stale', worker_id='worker-b', lease_token=job['lease_token']) is False
    assert q.get(jid)['status'] == 'running'
    assert q.fail(jid, 'retry me', worker_id='worker-a', lease_token=job['lease_token']) is True
    assert q.get(jid)['status'] == 'pending'

def test_worker_claim_requires_registered_node_and_enforces_registered_classes(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    from app.main import app
    q = JobQueue()
    light_id = q.enqueue('light-task', {}, compute_class='light')
    with TestClient(app) as client:
        headers = {'X-API-Key': 'secret'}
        unregistered = client.post('/workers/claim', headers=headers, json={
            'node_id': 'unknown-node', 'compute_classes': ['gpu'],
        })
        assert unregistered.status_code == 403

        registered = client.post('/workers/register', headers=headers, json={
            'node_id': 'light-only', 'cpu': 2, 'memory_gb': 4, 'classes': ['light'],
        })
        assert registered.status_code == 200
        forbidden = client.post('/workers/claim', headers=headers, json={
            'node_id': 'light-only', 'compute_classes': ['gpu'],
        })
        assert forbidden.status_code == 403
        forbidden_heavy = client.post('/workers/claim', headers=headers, json={
            'node_id': 'light-only', 'compute_classes': ['heavy'],
        })
        assert forbidden_heavy.status_code == 403
        allowed = client.post('/workers/claim', headers=headers, json={
            'node_id': 'light-only', 'compute_classes': ['light'],
        })
        assert allowed.status_code == 200
        assert allowed.json()['job']['id'] == light_id

def test_worker_api_enforces_registered_heavy_job_concurrency_limit(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    from app.main import app
    q = JobQueue()
    first_id = q.enqueue('heavy-a', {}, compute_class='heavy')
    second_id = q.enqueue('heavy-b', {}, compute_class='heavy')
    with TestClient(app) as client:
        headers = {'X-API-Key': 'secret'}
        registered = client.post('/workers/register', headers=headers, json={
            'node_id': 'limited-node', 'cpu': 2, 'memory_gb': 4,
            'classes': ['heavy'], 'max_heavy_jobs': 1,
        })
        assert registered.status_code == 200
        first = client.post('/workers/claim', headers=headers, json={
            'node_id': 'limited-node', 'compute_classes': ['heavy'],
        })
        assert first.json()['job']['id'] == first_id
        blocked = client.post('/workers/claim', headers=headers, json={
            'node_id': 'limited-node', 'compute_classes': ['heavy'],
        })
        assert blocked.json()['job'] is None
        completed = client.post('/workers/complete', headers=headers, json={
            'node_id': 'limited-node', 'job_id': first_id,
            'lease_token': first.json()['job']['lease_token'],
        })
        assert completed.status_code == 200
        second = client.post('/workers/claim', headers=headers, json={
            'node_id': 'limited-node', 'compute_classes': ['heavy'],
        })
        assert second.json()['job']['id'] == second_id

def test_worker_artifact_upload_rejects_wrong_content_and_stale_lease(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    monkeypatch.setenv('ACE_ARTIFACT_INBOX', str(tmp_path / 'lease-inbox'))
    from app.main import app
    q = JobQueue()
    job_id = q.enqueue('render_short', render_payload('expected-content', 'artifact.mp4'), compute_class='heavy')
    with TestClient(app) as client:
        client.post('/workers/register', headers={'X-API-Key': 'secret'}, json={
            'node_id': 'lease-node', 'cpu': 2, 'memory_gb': 8, 'classes': ['heavy'],
        })
        job = q.claim(worker_id='lease-node', compute_classes=('heavy',))
        common = {'node_id': 'lease-node', 'job_id': job_id,
                  'lease_token': job['lease_token']}
        wrong_content = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
            data={**common, 'content_id': 'other-content'},
            files={'file': ('artifact.mp4', b'x', 'video/mp4')})
        assert wrong_content.status_code == 403
        stale = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
            data={**common, 'content_id': 'expected-content', 'lease_token': 'stale-token'},
            files={'file': ('artifact.mp4', b'x', 'video/mp4')})
        assert stale.status_code == 409
    assert not list((tmp_path / 'lease-inbox').rglob('*'))

def test_worker_artifact_upload_rejects_symlink_escape(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv('ACE_API_KEY', 'secret')
    inbox = tmp_path / 'artifact-inbox'
    inbox.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (inbox / 'music-safe').symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv('ACE_ARTIFACT_INBOX', str(inbox))
    from app.main import app
    q = JobQueue()
    job_id = q.enqueue('render_short', render_payload('music-safe', 'escape.mp4'), compute_class='heavy')
    with TestClient(app) as client:
        client.post('/workers/register', headers={'X-API-Key': 'secret'}, json={
            'node_id': 'symlink-node', 'cpu': 2, 'memory_gb': 8, 'classes': ['heavy'],
        })
        job = q.claim(worker_id='symlink-node', compute_classes=('heavy',))
        response = client.post('/workers/artifact', headers={'X-API-Key': 'secret'},
            data={'node_id': 'symlink-node', 'content_id': 'music-safe',
                  'job_id': job_id, 'lease_token': job['lease_token']},
            files={'file': ('escape.mp4', b'blocked', 'video/mp4')})
    assert response.status_code == 400
    assert not list(outside.iterdir())

def test_remote_worker_requires_tls_except_loopback_development():
    import pytest
    from app.infrastructure.remote_worker import RemoteWorkerAgent

    with pytest.raises(ValueError, match="must use HTTPS"):
        RemoteWorkerAgent("http://controller.example.com", "secret")
    with pytest.raises(ValueError, match="must use HTTPS"):
        RemoteWorkerAgent("https://user:pass@controller.example.com", "secret")
    assert RemoteWorkerAgent("https://controller.example.com", "secret")
    assert RemoteWorkerAgent("http://127.0.0.1:8080", "secret")

def test_expired_worker_lease_cannot_be_completed_failed_or_extended(tmp_path, monkeypatch):
    setup_db(tmp_path, monkeypatch)
    q = JobQueue()
    complete_id = q.enqueue('complete-expired', {})
    fail_id = q.enqueue('fail-expired', {})
    heartbeat_id = q.enqueue('heartbeat-expired', {})
    complete_job = q.claim(worker_id='worker-expired')
    fail_job = q.claim(worker_id='worker-expired')
    heartbeat_job = q.claim(worker_id='worker-expired')
    with database.connect() as conn:
        conn.execute("UPDATE jobs SET lease_until=? WHERE id IN (?,?,?)",
                     ('2000-01-01T00:00:00+00:00', complete_id, fail_id, heartbeat_id))
    assert q.complete(complete_id, worker_id='worker-expired',
                      lease_token=complete_job['lease_token']) is False
    assert q.fail(fail_id, 'late failure', worker_id='worker-expired',
                  lease_token=fail_job['lease_token']) is False
    assert q.heartbeat(heartbeat_id, worker_id='worker-expired',
                       lease_token=heartbeat_job['lease_token']) is False
    assert q.get(complete_id)['status'] == 'running'
    assert q.get(fail_id)['status'] == 'running'
    assert q.get(heartbeat_id)['status'] == 'running'


def test_remote_animation_artifact_transfer_and_completion_enqueue_finalizer(tmp_path, monkeypatch):
    import hashlib
    import json

    setup_db(tmp_path, monkeypatch)
    monkeypatch.setenv("ACE_API_KEY", "animation-secret")
    inbox = tmp_path / "animation-inbox"
    monkeypatch.setenv("ACE_ARTIFACT_INBOX", str(inbox))
    content_id = "remote-animation"
    scenes_name = "scenes-" + ("a" * 16) + ".json"
    input_dir = inbox / content_id / "inputs"
    input_dir.mkdir(parents=True)
    scene_bytes = b'[{"animation":{"background":"crypt","characters":[{"name":"Ruin","action":"idle","position":"center"}]}}]'
    (input_dir / scenes_name).write_bytes(scene_bytes)
    contract = {
        "schema_version": 1, "content_id": content_id,
        "audio_name": "audio-" + ("b" * 16) + ".wav",
        "scenes_name": scenes_name, "output_name": "final.mp4",
        "width": 320, "height": 568, "fps": 6, "target_seconds": 6,
        "audio_sha256": "b" * 64, "scenes_sha256": hashlib.sha256(scene_bytes).hexdigest(),
        "subtitle_name": None, "subtitle_sha256": None,
    }
    q = JobQueue()
    job_id = q.enqueue(
        "render_animation",
        {"content_id": content_id, "animation_contract": contract},
        compute_class="heavy",
    )
    from app.main import app
    with TestClient(app) as client:
        headers = {"X-API-Key": "animation-secret"}
        registered = client.post("/workers/register", headers=headers, json={
            "node_id": "animation-node", "cpu": 4, "memory_gb": 16,
            "classes": ["heavy"], "max_heavy_jobs": 1,
        })
        assert registered.status_code == 200
        job = q.claim(worker_id="animation-node", compute_classes=("heavy",))
        assert job["id"] == job_id
        download = client.get(
            f"/workers/artifact/{job_id}/{scenes_name}",
            headers={
                **headers, "X-Worker-Node": "animation-node",
                "X-Worker-Lease": job["lease_token"],
            },
        )
        assert download.status_code == 200
        assert download.content == scene_bytes

        video = b"encoded-animation-video"
        upload = client.post("/workers/artifact", headers=headers, data={
            "node_id": "animation-node", "content_id": content_id,
            "job_id": job_id, "lease_token": job["lease_token"],
        }, files={"file": ("final.mp4", video, "video/mp4")})
        assert upload.status_code == 200
        completed = client.post("/workers/complete", headers=headers, json={
            "node_id": "animation-node", "job_id": job_id,
            "lease_token": job["lease_token"],
            "result": {
                "artifact": "final.mp4",
                "output_sha256": hashlib.sha256(video).hexdigest(),
                "size_bytes": len(video),
                "render_mode": "rigged_2d",
            },
        })
        assert completed.status_code == 200

    assert q.get(job_id)["status"] == "completed"
    with database.connect() as conn:
        finalizer = conn.execute(
            "SELECT type,status,payload_json FROM jobs WHERE type='finalize_render'"
        ).fetchone()
    assert finalizer and finalizer["status"] == "pending"
    finalize_payload = json.loads(finalizer["payload_json"])
    assert finalize_payload["content_id"] == content_id
    assert finalize_payload["render_job_id"] == job_id
    assert finalize_payload["render_result"]["size_bytes"] == len(video)


def test_oracle_local_worker_defaults_to_light_compute_only(monkeypatch):
    from app.queue.worker import Worker
    worker = Worker(notifier=object())
    assert worker.compute_classes == ("light", "music")
    assert "heavy" not in worker.compute_classes
    assert "gpu" not in worker.compute_classes
