import json
import uuid
from datetime import datetime, timedelta, timezone
from app.queue.queue import JobQueue
from app.database.database import connect


class Scheduler:
    """Persistent interval scheduler backed by the same SQLite database as the queue."""
    def __init__(self, queue=None):
        self.queue = queue or JobQueue()

    def schedule(self, job_type, payload, *, priority=50, max_attempts=3):
        return self.queue.enqueue(job_type, payload, priority=priority, max_attempts=max_attempts)

    def register_interval(self, name, job_type, payload, interval_seconds, *, priority=50, max_attempts=3, start_at=None):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        now = datetime.now(timezone.utc)
        next_run = start_at or now
        if next_run.tzinfo is None:
            next_run = next_run.replace(tzinfo=timezone.utc)
        sid = str(uuid.uuid4())
        with connect() as conn:
            conn.execute("""INSERT INTO schedules
                (id,name,job_type,payload_json,interval_seconds,priority,max_attempts,enabled,next_run_at,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET job_type=excluded.job_type,payload_json=excluded.payload_json,
                interval_seconds=excluded.interval_seconds,priority=excluded.priority,max_attempts=excluded.max_attempts,
                enabled=excluded.enabled,next_run_at=excluded.next_run_at,updated_at=excluded.updated_at""",
                (sid,name,job_type,json.dumps(payload),int(interval_seconds),priority,max_attempts,1,next_run.isoformat(),now.isoformat(),now.isoformat()))
        return name

    def register_monthly(self, name, job_type, payload, *, priority=50, max_attempts=3, start_at=None):
        """Register a true calendar-month schedule, anchored to the first day of a month."""
        now = datetime.now(timezone.utc)
        if start_at is None:
            if now.month == 12:
                start_at = now.replace(year=now.year + 1, month=1, day=1, hour=3, minute=0, second=0, microsecond=0)
            else:
                start_at = now.replace(month=now.month + 1, day=1, hour=3, minute=0, second=0, microsecond=0)
        if start_at.tzinfo is None:
            start_at = start_at.replace(tzinfo=timezone.utc)
        sid = str(uuid.uuid4())
        with connect() as conn:
            conn.execute(
                """INSERT INTO schedules
                   (id,name,job_type,payload_json,interval_seconds,calendar_monthly,priority,max_attempts,enabled,next_run_at,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(name) DO UPDATE SET job_type=excluded.job_type,
                   payload_json=excluded.payload_json,calendar_monthly=1,
                   priority=excluded.priority,max_attempts=excluded.max_attempts,
                   enabled=1,next_run_at=CASE WHEN schedules.enabled=1 THEN schedules.next_run_at ELSE excluded.next_run_at END,
                   updated_at=excluded.updated_at""",
                (sid,name,job_type,json.dumps(payload),0,1,priority,max_attempts,1,
                 start_at.isoformat(),now.isoformat(),now.isoformat()),
            )
        return name

    def disable(self, name):
        with connect() as conn:
            conn.execute("UPDATE schedules SET enabled=0,updated_at=? WHERE name=?", (datetime.now(timezone.utc).isoformat(), name))

    def enable(self, name, *, start_at=None):
        now = datetime.now(timezone.utc)
        start = start_at or now
        with connect() as conn:
            conn.execute("UPDATE schedules SET enabled=1,next_run_at=?,updated_at=? WHERE name=?", (start.isoformat(),now.isoformat(),name))

    def run_due(self, *, limit=20):
        """Atomically claim due schedules and enqueue at most one occurrence each."""
        now = datetime.now(timezone.utc)
        due=[]
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows=conn.execute("SELECT * FROM schedules WHERE enabled=1 AND next_run_at<=? ORDER BY next_run_at LIMIT ?",(now.isoformat(),limit)).fetchall()
            for row in rows:
                payload=json.loads(row['payload_json'])
                jid=self.queue._enqueue_conn(conn,row['job_type'],payload,priority=row['priority'],max_attempts=row['max_attempts'])
                if row['calendar_monthly']:
                    if now.month == 12:
                        next_run = now.replace(year=now.year + 1, month=1, day=1, hour=3, minute=0, second=0, microsecond=0)
                    else:
                        next_run = now.replace(month=now.month + 1, day=1, hour=3, minute=0, second=0, microsecond=0)
                else:
                    next_run=now+timedelta(seconds=row['interval_seconds'])
                conn.execute("UPDATE schedules SET next_run_at=?,last_run_at=?,updated_at=? WHERE id=?",(next_run.isoformat(),now.isoformat(),now.isoformat(),row['id']))
                due.append((row['name'],jid))
            conn.execute("COMMIT")
        return due

    def heartbeat(self):
        return {"time": datetime.now(timezone.utc).isoformat(), "jobs": self.queue.counts()}
