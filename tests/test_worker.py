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


def test_worker_progress_emails_skip_routine_polling_but_cover_production(tmp_path, monkeypatch):
    db = tmp_path / "worker-notify.db"
    monkeypatch.setattr("app.database.database.DEFAULT_DB", db)
    initialize(db)

    class Notifier:
        def __init__(self):
            self.events = []
        def send(self, event, subject, details):
            self.events.append(event)

    notifier = Notifier()
    queue = JobQueue()
    async def handler(job):
        return None

    routine_id = queue.enqueue("plan_content", {})
    worker = Worker(queue=queue, notifier=notifier)
    worker.register("plan_content", handler)
    asyncio.run(worker.run_once())
    assert queue.get(routine_id)["status"] == "completed"
    assert "job_started" not in notifier.events
    assert "job_completed" not in notifier.events

    production_id = queue.enqueue("produce_short", {})
    worker.register("produce_short", handler)
    asyncio.run(worker.run_once())
    assert queue.get(production_id)["status"] == "completed"
    assert notifier.events.count("job_started") == 1
    assert notifier.events.count("job_completed") == 1
