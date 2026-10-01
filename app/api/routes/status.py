import json
from fastapi import APIRouter, Depends
from app.api.auth import require_api_key
from app.database.database import connect

router = APIRouter(prefix="/status", tags=["system"])

@router.get("")
async def status(_auth=Depends(require_api_key)):
    with connect() as conn:
        jobs = {r["status"]: r["count"] for r in conn.execute("SELECT status, COUNT(*) count FROM jobs GROUP BY status")}
        schedules = [dict(r) for r in conn.execute("SELECT name, enabled, next_run_at, last_run_at FROM schedules ORDER BY name")]
        providers = []
        for r in conn.execute("""SELECT p.id,p.enabled,p.license_status,c.remaining,c.limit_value,c.reset_at,c.cooldown_until,c.health,c.last_success_at,c.last_error_at,c.last_error
                                FROM providers p LEFT JOIN provider_capacity c ON c.provider_id=p.id ORDER BY p.id"""):
            providers.append(dict(r))
        stale = conn.execute("SELECT COUNT(*) n FROM jobs WHERE status='running' AND lease_until IS NOT NULL AND julianday(lease_until) < julianday('now')").fetchone()["n"]
    from datetime import datetime, timezone, timedelta
    worker_rows = []
    now = datetime.now(timezone.utc)
    with connect() as conn:
        for r in conn.execute("SELECT * FROM compute_nodes ORDER BY node_id"):
            item = dict(r)
            hb = item.get('last_heartbeat_at')
            if hb:
                try:
                    age = (now - datetime.fromisoformat(hb)).total_seconds()
                except ValueError:
                    age = None
            else:
                age = None
            item['heartbeat_age_seconds'] = age
            item['online'] = bool(item.get('healthy')) and age is not None and age <= 180
            worker_rows.append(item)
    return {"status": "ok", "jobs": jobs, "stale_running_jobs": stale, "schedules": schedules, "providers": providers, "compute_workers": worker_rows}
