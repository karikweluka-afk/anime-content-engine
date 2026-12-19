"""Deterministic, fail-closed evidence production for publication admission.

These checks are deliberately scoped: local text rules and asset provenance do
not claim to predict YouTube Content ID or every Community Guidelines decision.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from app.database import database
from app.publishing.safety import scan_text_policy

_PENDING = {"", "pending", "inconclusive", "unknown"}
_AUDIENCE = {"made_for_kids", "not_made_for_kids"}


class AutomatedEvidenceProducer:
    VERSION = "local-evidence-v1"

    def produce(self, content_id: str) -> dict:
        with database.connect() as conn:
            item = conn.execute(
                "SELECT id,type,title,metadata_json FROM content_items WHERE id=?",
                (content_id,),
            ).fetchone()
            if not item:
                return {"ok": False, "error": "content item does not exist"}
            try:
                meta = json.loads(item["metadata_json"] or "{}")
            except (TypeError, ValueError):
                meta = {}
            assets = conn.execute(
                "SELECT asset_type,license_status,metadata_json FROM assets"
            ).fetchall()

        linked_assets = []
        rights_complete = True
        any_third_party = bool(meta.get("third_party_content", False))
        for asset in assets:
            try:
                ameta = json.loads(asset["metadata_json"] or "{}")
            except (TypeError, ValueError):
                continue
            linked_ids = set(str(value) for value in (ameta.get("content_ids") or []))
            if ameta.get("content_id"):
                linked_ids.add(str(ameta["content_id"]))
            if str(content_id) not in linked_ids:
                continue
            linked_assets.append(asset)
            rights_map = ameta.get("content_rights")
            use = rights_map.get(str(content_id)) if isinstance(rights_map, dict) else None
            license_status = use.get("license_status", asset["license_status"]) if isinstance(use, dict) else asset["license_status"]
            cleared = use.get("rights_cleared") is True if isinstance(use, dict) else ameta.get("rights_cleared") is True
            third_party = bool(use.get("third_party_content", False)) if isinstance(use, dict) else bool(ameta.get("third_party_content", False))
            third_party_cleared = use.get("third_party_rights_cleared") is True if isinstance(use, dict) else ameta.get("third_party_rights_cleared") is True
            any_third_party = any_third_party or third_party
            if license_status != "commercial_ok" or not cleared or (third_party and not third_party_cleared):
                rights_complete = False
        rights_complete = rights_complete and bool(linked_assets)

        episode = meta.get("episode") if isinstance(meta.get("episode"), dict) else {}
        scene_text = " ".join(
            str(scene.get(key) or "")
            for scene in (episode.get("scenes") or [])
            if isinstance(scene, dict)
            for key in ("action", "dialogue", "visual_prompt")
        )
        combined_text = " ".join([
            str(item["title"] or ""),
            *(str(meta.get(key) or "") for key in (
                "title", "youtube_title", "description", "narration", "lyrics", "logline",
            )),
            str(episode.get("narration") or ""),
            str(episode.get("logline") or ""),
            scene_text,
        ])
        policy_flags = scan_text_policy(combined_text)
        policy_status = "fail" if policy_flags else "pass"
        if str(meta.get("policy_status") or "").lower() in _PENDING:
            meta["policy_status"] = policy_status
        if str(meta.get("safety_scan_status") or "").lower() in _PENDING:
            meta["safety_scan_status"] = policy_status

        audience = str(meta.get("audience_classification") or "").strip().lower()
        configured_audience = str(os.getenv("YOUTUBE_AUDIENCE_CLASSIFICATION", "")).strip().lower()
        if audience not in _AUDIENCE and configured_audience in _AUDIENCE:
            audience = configured_audience
            meta["audience_classification"] = audience
        if audience in _AUDIENCE:
            if str(meta.get("audience_classification_status") or "").lower() in _PENDING:
                meta["audience_classification_status"] = "pass"
        elif str(meta.get("audience_classification_status") or "").lower() in _PENDING:
            meta["audience_classification_status"] = "inconclusive"

        original_work = meta.get("original_work") is True
        if original_work and rights_complete and not any_third_party:
            if str(meta.get("copyright_status") or "").lower() in _PENDING | {"unverified"}:
                meta["copyright_status"] = "original"
            if str(meta.get("copyright_scan_status") or "").lower() in _PENDING | {"requires_review"}:
                meta["copyright_scan_status"] = "not_needed_original"
            meta["copyright_evidence_basis"] = "original_work_and_verified_asset_provenance"
        elif meta.get("copyright_status") not in {"original", "cleared"} or not rights_complete:
            if str(meta.get("copyright_scan_status") or "").lower() in _PENDING:
                meta["copyright_scan_status"] = "requires_review"

        ai_generated = meta.get("ai_generated_media")
        if ai_generated is True:
            if meta.get("contains_synthetic_media") is True:
                # The publisher sends YouTube's containsSyntheticMedia=true
                # declaration in the upload status object.
                meta["ai_disclosed"] = True
                if str(meta.get("ai_disclosure_status") or "").lower() in _PENDING:
                    meta["ai_disclosure_status"] = "pass"
            elif str(meta.get("ai_disclosure_status") or "").lower() in _PENDING:
                meta["ai_disclosure_status"] = "inconclusive"
        elif ai_generated is False:
            meta.setdefault("ai_disclosure_status", "not_required")

        meta["automated_evidence"] = {
            "version": self.VERSION,
            "produced_at": datetime.now(timezone.utc).isoformat(),
            "policy": {"status": policy_status, "flags": policy_flags},
            "safety": {"status": policy_status, "flags": policy_flags},
            "asset_provenance": {
                "status": "pass" if rights_complete and not any_third_party else "inconclusive",
                "linked_asset_count": len(linked_assets),
                "third_party_content": any_third_party,
            },
            "audience": {"status": meta.get("audience_classification_status", "inconclusive")},
            "synthetic_media": {
                "status": meta.get("ai_disclosure_status", "not_required"),
                "contains_synthetic_media": meta.get("contains_synthetic_media") is True,
            },
            "scope_note": "Local text-risk rules and asset provenance only; not a YouTube Content ID or platform decision.",
        }
        with database.connect() as conn:
            conn.execute(
                "UPDATE content_items SET metadata_json=?,updated_at=datetime('now') WHERE id=?",
                (json.dumps(meta, sort_keys=True), content_id),
            )
        return {
            "ok": not policy_flags,
            "policy_flags": policy_flags,
            "linked_asset_count": len(linked_assets),
            "rights_complete": rights_complete,
            "audience_classification": audience or None,
            "ai_disclosure_status": meta.get("ai_disclosure_status"),
        }
