import asyncio
from app.database.database import initialize
from app.queue.queue import JobQueue
from app.queue.worker import Worker

def test_worker_completes_job(tmp_path, monkeypatch):
    db = tmp_path / "worker.db"
    monkeypatch.setattr("app.database.database.DEFAULT_DB", db)
    initialize(db)
    queue = JobQueue()
    job_id = queue.enqueue("PING", {"x": 1})
    seen = []
    async def handler(job):
        seen.append(job["payload"]["x"])
    worker = Worker(queue=queue)
    worker.register("PING", handler)
    asyncio.run(worker.run_once())
    assert seen == [1]
    assert queue.get(job_id)["status"] == "completed"
