import json
import os
from datetime import datetime, timezone
from app.database import database


def _dt(value):
    if not value: return None
    try: return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError: return None

class ProviderRegistry:
    def register(self, provider_id, kind, adapter, capabilities, license_status="unknown", metadata=None):
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("""INSERT INTO providers
                (id,kind,adapter,enabled,capabilities_json,license_status,metadata_json,created_at,updated_at)
                VALUES (?,?,?,1,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, adapter=excluded.adapter,
                capabilities_json=excluded.capabilities_json, license_status=excluded.license_status,
                metadata_json=excluded.metadata_json, updated_at=excluded.updated_at""",
                (provider_id, kind, adapter, json.dumps(capabilities), license_status, json.dumps(metadata or {}), now, now))

    def set_capacity(self, provider_id, remaining=None, limit_value=None, reset_at=None,
                     cooldown_until=None, health=None, last_error=None):
        """Patch capacity state; omitted values never erase known quota telemetry."""
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            row = conn.execute("SELECT remaining,limit_value,reset_at,cooldown_until,health,last_error FROM provider_capacity WHERE provider_id=?", (provider_id,)).fetchone()
            if row is None:
                conn.execute("""INSERT INTO provider_capacity
                    (provider_id,remaining,limit_value,reset_at,cooldown_until,health,last_error,updated_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (provider_id, remaining, limit_value, reset_at, cooldown_until, health or "unknown", last_error, now))
            else:
                conn.execute("""UPDATE provider_capacity SET
                    remaining=COALESCE(?,remaining), limit_value=COALESCE(?,limit_value),
                    reset_at=COALESCE(?,reset_at), cooldown_until=COALESCE(?,cooldown_until),
                    health=COALESCE(?,health), last_error=COALESCE(?,last_error), updated_at=?
                    WHERE provider_id=?""",
                    (remaining, limit_value, reset_at, cooldown_until, health, last_error, now, provider_id))

    def _reset_expired(self, conn):
        now = datetime.now(timezone.utc)
        rows = conn.execute(
            """SELECT provider_id,limit_value,reset_at,cooldown_until,health
               FROM provider_capacity
               WHERE reset_at IS NOT NULL OR cooldown_until IS NOT NULL"""
        ).fetchall()
        for row in rows:
            reset = _dt(row["reset_at"])
            cooldown = _dt(row["cooldown_until"])
            if reset and reset <= now and row["limit_value"] is not None:
                # Quota reset restores the measured limit, but must not undo
                # permanent disablement (e.g. revoked credentials).
                conn.execute(
                    """UPDATE provider_capacity SET remaining=limit_value,reset_at=NULL,
                       cooldown_until=NULL,
                       health=CASE WHEN health IN ('healthy','unknown','degraded') THEN 'healthy' ELSE health END,
                       last_error=CASE WHEN health IN ('healthy','unknown','degraded') THEN NULL ELSE last_error END,
                       updated_at=? WHERE provider_id=?""",
                    (now.isoformat(), row["provider_id"]),
                )
            elif cooldown and cooldown <= now and row["health"] == "degraded":
                conn.execute(
                    """UPDATE provider_capacity SET health='healthy',cooldown_until=NULL,
                       last_error=NULL,updated_at=? WHERE provider_id=? AND health='degraded'""",
                    (now.isoformat(), row["provider_id"]),
                )

    def available(self, capability, *, commercial_only=True):
        with database.connect() as conn:
            self._reset_expired(conn)
            now = datetime.now(timezone.utc).isoformat()
            rows = conn.execute("""SELECT p.*, c.remaining,c.limit_value,c.reset_at,c.cooldown_until,c.health
                FROM providers p LEFT JOIN provider_capacity c ON c.provider_id=p.id
                WHERE p.enabled=1 AND EXISTS (SELECT 1 FROM json_each(p.capabilities_json) WHERE value=?)
                  AND (?=0 OR p.license_status='commercial_ok')
                  AND (c.cooldown_until IS NULL OR c.cooldown_until<=?)
                  AND (c.health IS NULL OR c.health IN ('healthy','unknown'))
                  AND (c.remaining IS NULL OR c.remaining>0)
                ORDER BY CAST(json_extract(p.metadata_json,'$.pool_priority') AS INTEGER) ASC,
                         CASE WHEN c.remaining IS NULL THEN 1 ELSE 0 END, p.id""", (capability, int(commercial_only), now)).fetchall()
        return [dict(r) for r in rows]

    def get(self, provider_id):
        with database.connect() as conn:
            self._reset_expired(conn)
            row = conn.execute("""SELECT p.*,c.remaining,c.limit_value,c.reset_at,c.cooldown_until,c.health
                FROM providers p LEFT JOIN provider_capacity c ON c.provider_id=p.id WHERE p.id=?""", (provider_id,)).fetchone()
        return dict(row) if row else None

    def reserve(self, provider_id, units=1, *, usage_job_id=None, capability=None, content_id=None):
        """Atomically reserve finite capacity. Returns False if another worker won it."""
        units = float(units)
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._reset_expired(conn)
            provider = conn.execute("SELECT metadata_json FROM providers WHERE id=?", (provider_id,)).fetchone()
            metadata = json.loads(provider["metadata_json"] or "{}") if provider else {}
            if metadata.get("cost_tier") == "free":
                daily_limit = max(1, int(os.getenv("FREE_PROVIDER_DAILY_REQUEST_LIMIT", "3")))
                used_today = conn.execute(
                    "SELECT COUNT(*) FROM provider_usage WHERE provider_id=? AND date(created_at)=date('now') AND units>0",
                    (provider_id,),
                ).fetchone()[0]
                if int(used_today) >= daily_limit:
                    conn.execute("ROLLBACK")
                    return False
            row = conn.execute("SELECT remaining FROM provider_capacity WHERE provider_id=?", (provider_id,)).fetchone()
            if row is not None and row["remaining"] is not None:
                if float(row["remaining"]) < units:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute("UPDATE provider_capacity SET remaining=remaining-?,updated_at=? WHERE provider_id=?", (units, now, provider_id))
            import uuid
            reservation_id=str(uuid.uuid4())
            conn.execute("INSERT INTO provider_usage(id,provider_id,capability,units,reserved,job_id,content_id,created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (reservation_id, provider_id, capability or "", units, units, usage_job_id, content_id, now))
            conn.execute("COMMIT")
            return reservation_id

    def finalize_usage(self, reservation_id, *, actual, success, error=None):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("UPDATE provider_usage SET units=?,success=?,error=? WHERE id=?", (float(actual),int(bool(success)),error,reservation_id))

    def refund(self, provider_id, units=1):
        units=float(units); now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("UPDATE provider_capacity SET remaining=remaining+?,updated_at=? WHERE provider_id=? AND remaining IS NOT NULL", (units,now,provider_id))

    def reconcile(self, provider_id, reserved, actual, reset_at=None):
        reserved=float(reserved); actual=float(actual); delta=actual-reserved
        if delta>0: self.consume(provider_id, delta, reset_at)
        elif delta<0: self.refund(provider_id, -delta)
        else: self.set_capacity(provider_id, reset_at=reset_at)

    def consume(self, provider_id, units=1, reset_at=None):
        units=float(units); now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            if reset_at:
                conn.execute("UPDATE provider_capacity SET reset_at=?,updated_at=? WHERE provider_id=?", (reset_at,now,provider_id))
            conn.execute("UPDATE provider_capacity SET remaining=MAX(0,remaining-?),updated_at=? WHERE provider_id=? AND remaining IS NOT NULL", (units,now,provider_id))

    def mark_success(self, provider_id, reset_at=None, telemetry=None):
        now=datetime.now(timezone.utc).isoformat(); telemetry=telemetry or {}
        remaining=telemetry.get("remaining_requests")
        limit_value=telemetry.get("limit_requests")
        try: remaining=float(remaining) if remaining is not None else None
        except (TypeError,ValueError): remaining=None
        try: limit_value=float(limit_value) if limit_value is not None else None
        except (TypeError,ValueError): limit_value=None
        with database.connect() as conn:
            conn.execute("""UPDATE provider_capacity SET
                remaining=COALESCE(?,remaining), limit_value=COALESCE(?,limit_value),
                reset_at=COALESCE(?,reset_at), health='healthy', cooldown_until=NULL,
                last_success_at=?,last_error=NULL,updated_at=?
                WHERE provider_id=?""", (remaining,limit_value,reset_at,now,now,provider_id))

    def mark_failure(self, provider_id, error, *, cooldown_until=None, health=None, reset_at=None):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("""UPDATE provider_capacity SET health=COALESCE(?,health),
                cooldown_until=COALESCE(?,cooldown_until),reset_at=COALESCE(?,reset_at),
                last_error=?,last_error_at=?,updated_at=? WHERE provider_id=?""",
                (health,cooldown_until,reset_at,str(error),now,now,provider_id))
