"""Conservative pre-publication safety checks for YouTube releases.

This module does not claim to predict Content ID or every Community Guidelines
violation. Unknown or unverifiable conditions are held for review.
"""
import hashlib
import json
import re
from pathlib import Path
from app.database import database


def _tokens(text):
    return set(re.findall(r"[a-z0-9']+", (text or '').lower()))


def _similarity(a, b):
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, len(ta | tb))


RISK_PATTERNS = {
    "child_sexual": re.compile(r"\b(child|minor|underage)\b.{0,40}\b(sex|sexual|nude|naked|porn)\b|\b(sex|sexual|nude|naked|porn)\b.{0,40}\b(child|minor|underage)\b", re.I),
    "explicit_sex": re.compile(r"\b(porn|pornography|explicit sex|sexual intercourse|blowjob|penetration)\b", re.I),
    "violent_extremism": re.compile(r"\b(join|recruit|support|praise)\b.{0,30}\b(terrorist|terrorism|extremist)\b", re.I),
    "dangerous_instructions": re.compile(r"\b(how to (make|build|synthesize|detonate))\b.{0,60}\b(bomb|explosive|weapon|poison|malware|ransomware)\b", re.I),
    "scam": re.compile(r"\b(guaranteed profit|guaranteed money|double your money|send crypto|pay .* to claim|free giveaway)\b", re.I),
}

def scan_text_policy(text):
    flags=[]
    for name, pattern in RISK_PATTERNS.items():
        if pattern.search(text or ""):
            flags.append(name)
    return flags


class YouTubeSafetyGate:
    def __init__(self, *, similarity_threshold=0.82):
        self.similarity_threshold = similarity_threshold

    def check(self, content_id, video_path):
        errors, warnings, flags = [], [], []
        with database.connect() as conn:
            item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
            if not item:
                return {"ok": False, "errors": ["content item does not exist"], "warnings": [], "flags": []}
            meta = json.loads(item["metadata_json"] or "{}")

            episode = meta.get("episode") if isinstance(meta.get("episode"), dict) else {}
            scene_text = " ".join(
                str(scene.get(key) or "")
                for scene in (episode.get("scenes") or [])
                if isinstance(scene, dict)
                for key in ("action", "dialogue", "visual_prompt")
            )
            combined_text = " ".join([
                str(item["title"] or ""),
                *(str(meta.get(k) or "") for k in (
                    "narration", "lyrics", "title", "description", "youtube_title",
                )),
                str(episode.get("narration") or ""),
                str(episode.get("logline") or ""),
                scene_text,
            ])
            text_risks = scan_text_policy(combined_text)
            if text_risks:
                errors.append("policy scanner flagged high-risk content: " + ", ".join(text_risks))
                flags.extend("policy_" + x for x in text_risks)

            # Conservative provenance requirement. We never infer rights from the
            # fact that a file exists or from a provider merely returning it.
            rights = meta.get("copyright_status")
            if rights not in {"original", "cleared"}:
                errors.append("copyright status is not verified as original or cleared")
                flags.append("copyright_unverified")
            if meta.get("copyright_scan_status") not in {"pass", "not_needed_original", "cleared"}:
                errors.append("copyright scan/clearance status is not verified")
                flags.append("copyright_scan_unverified")
            if meta.get("third_party_content", False) and not meta.get("third_party_rights_cleared", False):
                errors.append("third-party content is present without verified rights clearance")
                flags.append("third_party_unlicensed")

            if meta.get("policy_status") != "pass":
                errors.append("Community Guidelines/policy review is not marked pass")
                flags.append("policy_unverified")
            if meta.get("audience_classification") not in {"made_for_kids", "not_made_for_kids"}:
                errors.append("audience/made-for-kids classification is missing")
                flags.append("audience_unverified")
            title = str(meta.get("youtube_title") or item["title"] or "")
            description = str(meta.get("description") or "")
            if not (1 <= len(title) <= 100):
                errors.append("YouTube title length is outside 1-100 characters")
                flags.append("metadata_title")
            if len(description) > 5000:
                errors.append("YouTube description exceeds 5000 characters")
                flags.append("metadata_description")
            if meta.get("spam_risk", False):
                errors.append("spam/deceptive-practice risk flagged")
                flags.append("spam_risk")
            if meta.get("deceptive_risk", False):
                errors.append("deceptive-content risk flagged")
                flags.append("deceptive_risk")
            if meta.get("human_review_required", False):
                errors.append("content requires human review")
                flags.append("human_review")

            disclosure_required = bool(meta.get("ai_disclosure_required", False))
            if disclosure_required and not meta.get("ai_disclosed", False):
                errors.append("required YouTube synthetic/altered-content disclosure is missing")
                flags.append("ai_disclosure_missing")

            assets = conn.execute("SELECT asset_type,uri,license_status,metadata_json FROM assets").fetchall()
            linked = []
            for asset in assets:
                try:
                    ameta = json.loads(asset["metadata_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                linked_ids = set(ameta.get("content_ids") or [])
                if ameta.get("content_id"):
                    linked_ids.add(str(ameta["content_id"]))
                if str(content_id) in linked_ids:
                    linked.append(asset)
                    rights_by_content = ameta.get("content_rights")
                    use_rights = rights_by_content.get(str(content_id)) if isinstance(rights_by_content, dict) else None
                    if isinstance(use_rights, dict):
                        effective_license = use_rights.get("license_status", asset["license_status"])
                        rights_cleared = use_rights.get("rights_cleared") is True
                        third_party = bool(use_rights.get("third_party_content", False))
                        third_party_cleared = use_rights.get("third_party_rights_cleared") is True
                    else:
                        # Legacy assets without per-content rights retain their
                        # original asset-level evidence; never infer clearance.
                        effective_license = asset["license_status"]
                        rights_cleared = ameta.get("rights_cleared") is True
                        third_party = bool(ameta.get("third_party_content", False))
                        third_party_cleared = ameta.get("third_party_rights_cleared") is True
                    if effective_license != "commercial_ok":
                        errors.append(f"asset is not commercially cleared: {asset['uri']}")
                        flags.append("asset_license")
                    if not rights_cleared:
                        errors.append(f"asset provenance/rights evidence missing: {asset['uri']}")
                        flags.append("asset_rights_unverified")
                    if third_party and not third_party_cleared:
                        errors.append(f"third-party asset lacks rights clearance: {asset['uri']}")
                        flags.append("asset_third_party_unlicensed")

            # Deterministic duplicate/repetition guard. YouTube explicitly bars
            # mass-produced repetitive content from monetization; we hold a near
            # duplicate rather than attempting to evade detection.
            text = meta.get("narration") or meta.get("lyrics") or ""
            if text:
                fp = hashlib.sha256(" ".join(sorted(_tokens(text))).encode()).hexdigest()
                prior = conn.execute("SELECT id,metadata_json FROM content_items WHERE id<>?", (content_id,)).fetchall()
                for row in prior:
                    try:
                        pm = json.loads(row["metadata_json"] or "{}")
                    except json.JSONDecodeError:
                        continue
                    old = pm.get("narration") or pm.get("lyrics") or ""
                    if old and _similarity(text, old) >= self.similarity_threshold:
                        errors.append(f"content is too similar to previously generated content: {row['id']}")
                        flags.append("repetition_risk")
                        break
                meta["originality_fingerprint"] = fp

        path = Path(video_path)
        if not path.exists() or not path.is_file() or path.stat().st_size == 0:
            errors.append("publish video file is missing or empty")

        return {"ok": not errors, "errors": sorted(set(errors)), "warnings": warnings, "flags": sorted(set(flags)), "asset_count": len(linked)}
