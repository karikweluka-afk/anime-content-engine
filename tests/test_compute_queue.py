from app.queue.queue import JobQueue
from app.database import database


def test_jobs_are_claimed_by_compatible_compute_class(tmp_path, monkeypatch):
    db = tmp_path / 'engine.db'
    monkeypatch.setattr(database, 'DEFAULT_DB', db)
    database.initialize(db)
    q = JobQueue()
    q.enqueue('render', {'x': 1}, compute_class='heavy', idempotency_key='render:1')
    q.enqueue('research', {'x': 2}, compute_class='light', idempotency_key='research:1')
    light = q.claim(worker_id='light-1', compute_classes=('light',))
    heavy = q.claim(worker_id='heavy-1', compute_classes=('heavy',))
    assert light['type'] == 'research'
    assert heavy['type'] == 'render'
    assert light['worker_id'] == 'light-1'
    assert heavy['worker_id'] == 'heavy-1'
