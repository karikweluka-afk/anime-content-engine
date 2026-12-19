import json
import os
from pathlib import Path

from app.database import database
from app.publishing.safety import YouTubeSafetyGate
from app.publishing.media_qc import MediaQCError, inspect_media


class PublishGate:
    """Fail-closed automated publication admission; no human approval stage."""

    def check(self, content_id, video_path):
        evidence_error = None
        try:
            from app.publishing.evidence import AutomatedEvidenceProducer
            evidence = AutomatedEvidenceProducer().produce(content_id)
            if evidence.get("error"):
                evidence_error = evidence["error"]
        except Exception as exc:
            evidence_error = f"automated evidence production failed: {exc}"
        safety = YouTubeSafetyGate().check(content_id, video_path)
        errors = []
        if evidence_error:
            errors.append(evidence_error)
        with database.connect() as conn:
            item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
            if not item:
                return {"ok": False, "errors": ["content item does not exist"]}
            if item["status"] != "ready_to_publish":
                errors.append(f"content status is {item['status']}, expected ready_to_publish")
            try:
                meta = json.loads(item["metadata_json"] or "{}")
            except (TypeError, ValueError):
                meta = {}
                errors.append("content metadata is invalid")

            if os.getenv("REQUIRE_SCRIPT_EVIDENCE", "1") == "1" and item["type"] == "short":
                if meta.get("script_evidence_complete") is not True:
                    errors.append("script evidence gate failed")

            # Automated evidence producers must explicitly set every pass.
            # Missing, failed, and inconclusive states all block publication.
            accepted_copyright_states = {"pass", "not_needed_original", "cleared"}
            if meta.get("copyright_scan_status") not in accepted_copyright_states:
                errors.append("copyright scan is missing, failed, or inconclusive")
            for field, label in (
                ("policy_status", "platform policy scan"),
                ("audience_classification_status", "audience classification"),
                ("safety_scan_status", "safety scan"),
            ):
                if meta.get(field) != "pass":
                    errors.append(f"{label} is missing, failed, or inconclusive")

            ai_generated = meta.get("ai_generated_media")
            if ai_generated is True:
                if meta.get("ai_disclosure_status") != "pass":
                    errors.append("synthetic-media disclosure validation is not passing")
                if meta.get("contains_synthetic_media") is not True:
                    errors.append("synthetic-media disclosure flag is missing")
            elif ai_generated is not False:
                errors.append("AI-generated-media classification is missing")

            if meta.get("audience_classification") not in {"made_for_kids", "not_made_for_kids"}:
                errors.append("audience classification is missing or invalid")

            assets = conn.execute(
                "SELECT asset_type,license_status,uri,metadata_json FROM assets"
            ).fetchall()
            linked = []
            for asset in assets:
                try:
                    ameta = json.loads(asset["metadata_json"] or "{}")
                except (TypeError, ValueError):
                    continue
                content_ids = set(ameta.get("content_ids") or [])
                if ameta.get("content_id"):
                    content_ids.add(ameta["content_id"])
                if content_id in content_ids:
                    linked.append(asset)

            if not linked:
                errors.append("no registered production assets are linked to this content item")

            expected_video = Path(video_path).resolve()
            matching_video = []
            for asset in linked:
                ameta = json.loads(asset["metadata_json"] or "{}")
                rights_map = ameta.get("content_rights")
                use_rights = rights_map.get(str(content_id)) if isinstance(rights_map, dict) else None
                if isinstance(use_rights, dict):
                    license_status = use_rights.get("license_status", asset["license_status"])
                    rights_cleared = use_rights.get("rights_cleared") is True
                    third_party = use_rights.get("third_party_content", False)
                    third_party_cleared = use_rights.get("third_party_rights_cleared") is True
                else:
                    license_status = asset["license_status"]
                    rights_cleared = ameta.get("rights_cleared") is True
                    third_party = ameta.get("third_party_content", False)
                    third_party_cleared = ameta.get("third_party_rights_cleared") is True
                if license_status != "commercial_ok" or not rights_cleared:
                    errors.append(f"asset is not commercially cleared for this content use: {asset['uri']}")
                if third_party and not third_party_cleared:
                    errors.append(f"third-party rights are not cleared: {asset['uri']}")
                if asset["asset_type"] == "video":
                    try:
                        if Path(asset["uri"]).resolve() == expected_video:
                            matching_video.append(asset)
                    except (TypeError, OSError):
                        pass
            if not matching_video:
                errors.append("publish video does not match a registered, rights-cleared video asset")

            thumb = meta.get("thumbnail") if isinstance(meta.get("thumbnail"), dict) else {}
            thumb_path = thumb.get("youtube_thumbnail_path") or meta.get("thumbnail_path")
            if thumb_path:
                expected_thumb = Path(thumb_path).resolve()
                if not any(
                    asset["asset_type"] == "thumbnail"
                    and Path(asset["uri"]).resolve() == expected_thumb
                    for asset in linked
                ):
                    errors.append("YouTube thumbnail does not match a registered thumbnail asset")

        path = Path(video_path)
        if not path.is_file():
            errors.append("publish video file does not exist")
        elif path.stat().st_size == 0:
            errors.append("publish video file is empty")
        else:
            # Music releases require measurable, audible audio. A container with
            # an AAC stream is not enough: the previous release measured -91 dB.
            require_audio = item["type"] in {"music_longform", "music_video"}
            try:
                media_report = inspect_media(path, require_audio=require_audio)
            except MediaQCError as exc:
                errors.append(f"media QC failed: {exc}")
        errors.extend(safety.get("errors", []))

        import uuid
        with database.connect() as conn:
            conn.execute(
                """INSERT INTO safety_reviews
                   (id,content_id,status,errors_json,warnings_json,flags_json,created_at)
                   VALUES(?,?,?,?,?,?,datetime('now'))""",
                (
                    str(uuid.uuid4()), content_id,
                    "pass" if not errors else "blocked",
                    json.dumps(sorted(set(errors))),
                    json.dumps(safety.get("warnings", [])),
                    json.dumps(safety.get("flags", [])),
                ),
            )
        return {
            "ok": not errors,
            "errors": sorted(set(errors)),
            "warnings": safety.get("warnings", []),
            "flags": safety.get("flags", []),
            "asset_count": len(linked) if "linked" in locals() else 0,
        }
