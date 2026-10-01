from app.database.database import initialize
from app.queue.queue import JobQueue


def test_queue_round_trip(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr("app.database.database.DEFAULT_DB", db)

    initialize(db)

    q = JobQueue()
    job_id = q.enqueue("TEST", {"hello": "world"}, priority=90)
    job = q.claim()

    assert job["id"] == job_id
    assert job["status"] == "running"

    q.complete(job_id)
    assert q.get(job_id)["status"] == "completed"
