import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from app.database import database

def utcnow():
    return datetime.now(timezone.utc).isoformat()

def retry_time(attempts):
    seconds = min(3600, 30 * (2 ** max(0, attempts - 1)))
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()

class JobQueue:
    def _enqueue_conn(self, conn, job_type, payload, *, priority=50, max_attempts=3, job_id=None, idempotency_key=None, compute_class=None):
        if idempotency_key:
            existing = conn.execute("SELECT id FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if existing:
                return existing["id"]
        job_id = job_id or str(uuid.uuid4())
        compute_class = (compute_class or payload.get('_compute_class') or 'light').strip().lower()
        if compute_class not in {'light','heavy','music','gpu'}:
            compute_class = 'light'
        try:
            conn.execute("""INSERT INTO jobs
                (id,type,status,idempotency_key,priority,payload_json,max_attempts,created_at,compute_class)
                VALUES (?,?, 'pending',?,?,?, ?,?,?)""",
                (job_id, job_type, idempotency_key, priority, json.dumps(payload), max_attempts, utcnow(), compute_class))
        except __import__('sqlite3').IntegrityError:
            if idempotency_key:
                existing = conn.execute("SELECT id FROM jobs WHERE idempotency_key=?", (idempotency_key,)).fetchone()
                if existing:
                    return existing["id"]
            raise
        return job_id

    def enqueue(self, job_type: str, payload: dict[str, Any], *, priority=50,
                max_attempts=3, job_id=None, idempotency_key=None, compute_class=None):
        with database.connect() as conn:
            return self._enqueue_conn(conn, job_type, payload, priority=priority, max_attempts=max_attempts,
                                      job_id=job_id, idempotency_key=idempotency_key, compute_class=compute_class)

    def enqueue_conn(self, conn, job_type, payload, *, priority=50, max_attempts=3, job_id=None, idempotency_key=None, compute_class=None):
        return self._enqueue_conn(conn, job_type, payload, priority=priority, max_attempts=max_attempts,
                                  job_id=job_id, idempotency_key=idempotency_key, compute_class=compute_class)

    def claim(self, lease_seconds=1800, *, worker_id=None, compute_classes=None):
        compute_classes = tuple(compute_classes or ())
        with database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Enforce registered remote-node heavy capacity inside the same
            # write transaction as the claim, preventing concurrent claim races.
            if worker_id and compute_classes:
                node = conn.execute(
                    "SELECT max_heavy_jobs FROM compute_nodes WHERE node_id=? AND healthy=1",
                    (worker_id,),
                ).fetchone()
                heavy_classes = {"heavy", "music", "gpu"}
                if node and set(compute_classes).intersection(heavy_classes):
                    active_heavy = conn.execute(
                        """SELECT COUNT(*) FROM jobs WHERE worker_id=? AND status='running'
                           AND compute_class IN ('heavy','music','gpu')""",
                        (worker_id,),
                    ).fetchone()[0]
                    if active_heavy >= max(1, int(node["max_heavy_jobs"] or 1)):
                        compute_classes = tuple(c for c in compute_classes if c not in heavy_classes)
                        if not compute_classes:
                            conn.execute("COMMIT")
                            return None
            params=[utcnow()]
            clause="status='pending' AND (next_run_at IS NULL OR next_run_at<=?)"
            if compute_classes:
                placeholders=','.join('?' for _ in compute_classes)
                clause += f" AND compute_class IN ({placeholders})"
                params.extend(compute_classes)
            row = conn.execute(f"SELECT * FROM jobs WHERE {clause} ORDER BY priority DESC, created_at ASC LIMIT 1", params).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            now = datetime.now(timezone.utc)
            lease = (now + timedelta(seconds=lease_seconds)).isoformat()
            lease_token = uuid.uuid4().hex
            cur = conn.execute("""UPDATE jobs SET status='running', attempts=attempts+1,
                started_at=COALESCE(started_at,?), heartbeat_at=?, lease_until=?, worker_id=?, lease_token=? WHERE id=? AND status='pending'""",
                (now.isoformat(), now.isoformat(), lease, worker_id, lease_token, row["id"]))
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                return None
            conn.execute("COMMIT")
            result = dict(row)
            result["status"] = "running"
            result["attempts"] += 1
            result["lease_until"] = lease
            result["heartbeat_at"] = now.isoformat()
            result["worker_id"] = worker_id
            result["lease_token"] = lease_token
            result["payload"] = json.loads(result.pop("payload_json"))
            return result

    def complete(self, job_id, *, worker_id=None, lease_token=None):
        with database.connect() as conn:
            clause = "id=? AND status='running' AND lease_until>?"
            params = [job_id, utcnow()]
            if worker_id is not None:
                clause += " AND worker_id=?"; params.append(worker_id)
            if lease_token is not None:
                clause += " AND lease_token=?"; params.append(lease_token)
            cur = conn.execute(f"""UPDATE jobs SET status='completed', completed_at=?, error=NULL,
                next_run_at=NULL, lease_until=NULL, heartbeat_at=NULL, worker_id=NULL, lease_token=NULL WHERE {clause}""", [utcnow(), *params])
            return cur.rowcount == 1

    def fail(self, job_id, error, retry=True, *, worker_id=None, lease_token=None):
        with database.connect() as conn:
            row = conn.execute("SELECT attempts,max_attempts FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None: raise KeyError(job_id)
            clause = "id=? AND status='running' AND lease_until>?"; params = [job_id, utcnow()]
            if worker_id is not None:
                clause += " AND worker_id=?"; params.append(worker_id)
            if lease_token is not None:
                clause += " AND lease_token=?"; params.append(lease_token)
            if retry and row["attempts"] < row["max_attempts"]:
                cur = conn.execute(f"""UPDATE jobs SET status='pending', error=?, next_run_at=?,
                    lease_until=NULL, heartbeat_at=NULL, worker_id=NULL, lease_token=NULL WHERE {clause}""", [str(error), retry_time(row["attempts"]), *params])
            else:
                cur = conn.execute(f"""UPDATE jobs SET status='failed', error=?, completed_at=?,
                    lease_until=NULL, heartbeat_at=NULL, worker_id=NULL, lease_token=NULL WHERE {clause}""", [str(error), utcnow(), *params])
            return cur.rowcount == 1

    def heartbeat(self, job_id, lease_seconds=1800, *, worker_id=None, lease_token=None):
        now = datetime.now(timezone.utc)
        lease = (now + timedelta(seconds=lease_seconds)).isoformat()
        with database.connect() as conn:
            clause = "id=? AND status='running' AND lease_until>?"; params = [job_id, utcnow()]
            if worker_id is not None:
                clause += " AND worker_id=?"; params.append(worker_id)
            if lease_token is not None:
                clause += " AND lease_token=?"; params.append(lease_token)
            cur = conn.execute(f"UPDATE jobs SET heartbeat_at=?, lease_until=? WHERE {clause}", [now.isoformat(), lease, *params])
            return cur.rowcount == 1

    def recover_stale(self, stale_minutes=30):
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)).isoformat()
        with database.connect() as conn:
            cur = conn.execute("""UPDATE jobs SET status='pending', next_run_at=?, error='worker lease expired',
                lease_until=NULL, heartbeat_at=NULL, worker_id=NULL, lease_token=NULL WHERE status='running' AND
                ((lease_until IS NOT NULL AND lease_until<?) OR (lease_until IS NULL AND started_at<?))""", (utcnow(), cutoff, cutoff))
            return cur.rowcount

    def cancel(self, job_id):
        with database.connect() as conn:
            conn.execute("UPDATE jobs SET status='cancelled', completed_at=? WHERE id=? AND status IN ('pending','running')", (utcnow(), job_id))

    def get(self, job_id):
        with database.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row: return None
            item = dict(row); item["payload"] = json.loads(item.pop("payload_json")); return item

    def counts(self):
        with database.connect() as conn:
            rows = conn.execute("SELECT status,COUNT(*) count FROM jobs GROUP BY status").fetchall()
        return {r["status"]: r["count"] for r in rows}
