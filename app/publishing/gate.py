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
            review = meta.get("human_review")
            if meta.get("human_review_required", True) is not False or not isinstance(review, dict) or review.get("decision") != "approved":
                errors.append("explicit human review approval is required before publication")
            if os_required_evidence() and item["type"] == "short" and not meta.get("script_evidence_complete", False):
                errors.append("script evidence gate failed")
            assets = conn.execute("SELECT asset_type,license_status,uri,metadata_json FROM assets").fetchall()
            linked = []
            for asset in assets:
                try:
                    ameta = json.loads(asset["metadata_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                linked_content_ids = set(ameta.get("content_ids") or [])
                if ameta.get("content_id"):
                    linked_content_ids.add(ameta["content_id"])
                if content_id in linked_content_ids:
                    linked.append(asset)
            if not linked:
                errors.append("no registered production assets are linked to this content item")
            expected_video = Path(video_path).resolve()
            matching_video_assets = []
            for asset in linked:
                asset_metadata = json.loads(asset["metadata_json"] or "{}")
                content_rights = asset_metadata.get("content_rights")
                content_rights = content_rights.get(str(content_id)) if isinstance(content_rights, dict) else None
                if isinstance(content_rights, dict):
                    effective_license = content_rights.get("license_status", asset["license_status"])
                    rights_cleared = content_rights.get("rights_cleared") is True
                    if content_rights.get("third_party_content") and content_rights.get("third_party_rights_cleared") is not True:
                        rights_cleared = False
                else:
                    # Backward compatibility for assets registered before
                    # per-content rights snapshots were introduced.
                    effective_license = asset["license_status"]
                    rights_cleared = asset_metadata.get("rights_cleared") is True
                    if asset_metadata.get("third_party_content") and asset_metadata.get("third_party_rights_cleared") is not True:
                        rights_cleared = False
                if effective_license != "commercial_ok" or not rights_cleared:
                    errors.append(f"asset is not commercially cleared for this content use: {asset['uri']}")
                if asset["asset_type"] == "video":
                    try:
                        if Path(asset["uri"]).resolve() == expected_video:
                            matching_video_assets.append(asset)
                    except (TypeError, OSError):
                        continue
            if not matching_video_assets:
                errors.append("publish video does not match a registered, rights-cleared video asset")
            thumbnail_meta = meta.get("thumbnail") if isinstance(meta.get("thumbnail"), dict) else {}
            thumbnail_path = thumbnail_meta.get("youtube_thumbnail_path") or meta.get("thumbnail_path")
            if thumbnail_path:
                expected_thumbnail = Path(thumbnail_path).resolve()
                matching_thumbnails = []
                for asset in linked:
                    if asset["asset_type"] == "thumbnail":
                        try:
                            if Path(asset["uri"]).resolve() == expected_thumbnail:
                                matching_thumbnails.append(asset)
                        except (TypeError, OSError):
                            continue
                if not matching_thumbnails:
                    errors.append("YouTube thumbnail path does not match a registered rights-cleared thumbnail asset")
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
