import json
from pathlib import Path
from app.database import database
from app.publishing.safety import YouTubeSafetyGate


class PublishGate:
    """Deterministic pre-publication safety gate.

    It never decides whether content is artistically good. It only blocks a
    release when required production, evidence, file, or commercial-license
    conditions are not satisfied.
    """
    def check(self, content_id, video_path):
        safety = YouTubeSafetyGate().check(content_id, video_path)
        errors = []
        with database.connect() as conn:
            item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
            if not item:
                return {"ok": False, "errors": ["content item does not exist"]}
            if item["status"] != "ready_to_publish":
                errors.append(f"content status is {item['status']}, expected ready_to_publish")
            meta = json.loads(item["metadata_json"] or "{}")
            if os_required_evidence() and item["type"] == "short" and not meta.get("script_evidence_complete", False):
                errors.append("script evidence gate failed")
            assets = conn.execute("SELECT license_status,uri,metadata_json FROM assets").fetchall()
            linked = []
            for asset in assets:
                try:
                    ameta = json.loads(asset["metadata_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                if ameta.get("content_id") == content_id:
                    linked.append(asset)
            for asset in linked:
                if asset["license_status"] != "commercial_ok":
                    errors.append(f"asset is not commercially cleared: {asset['uri']}")
        path = Path(video_path)
        if not path.exists() or not path.is_file():
            errors.append("publish video file does not exist")
        elif path.stat().st_size == 0:
            errors.append("publish video file is empty")
        errors.extend(safety["errors"])
        import uuid
        with database.connect() as conn:
            conn.execute("INSERT INTO safety_reviews(id,content_id,status,errors_json,warnings_json,flags_json,created_at) VALUES(?,?,?,?,?,?,datetime('now'))",
                         (str(uuid.uuid4()), content_id, "pass" if not errors else "blocked", json.dumps(sorted(set(errors))), json.dumps(safety.get("warnings", [])), json.dumps(safety.get("flags", []))))
        return {"ok": not errors, "errors": sorted(set(errors)), "warnings": safety.get("warnings", []), "flags": safety.get("flags", []), "asset_count": len(linked) if 'linked' in locals() else 0}


def os_required_evidence():
    import os
    return os.getenv("REQUIRE_SCRIPT_EVIDENCE", "1") == "1"
