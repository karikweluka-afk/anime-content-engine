import asyncio
from app.database.database import initialize
from app.queue.queue import JobQueue
from app.queue.worker import Worker


def test_worker_honors_concurrency(tmp_path, monkeypatch):
    db = tmp_path / 'worker.db'
    monkeypatch.setattr('app.database.database.DEFAULT_DB', db)
    initialize()
    q = JobQueue()
    for i in range(4): q.enqueue('WAIT', {'i': i})
    active = 0
    peak = 0
    async def handler(job):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
    worker = Worker(concurrency=2, queue=q)
    worker.register('WAIT', handler)
    async def run():
        task = asyncio.create_task(worker.run_forever(0.001))
        while q.counts().get('completed', 0) < 4:
            await asyncio.sleep(0.005)
        worker.stop()
        await task
    asyncio.run(run())
    assert peak == 2
