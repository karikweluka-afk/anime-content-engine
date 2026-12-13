import hashlib
import json
import uuid
from pathlib import Path

from app.database import database


def _sha256_file(path, chunk_size=1024 * 1024):
    """Hash large media incrementally so asset registration has bounded memory use."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


class AssetStore:
    def register(self, asset_type, uri, *, license_status="unknown", metadata=None):
        metadata = dict(metadata or {})
        # A commercial licence label without affirmative rights evidence is
        # contradictory. Third-party material also needs its own clearance.
        if metadata.get("third_party_content") and metadata.get("third_party_rights_cleared") is not True:
            metadata["rights_cleared"] = False
        if license_status == "commercial_ok" and metadata.get("rights_cleared") is not True:
            license_status = "requires_review"
        content_id = metadata.get("content_id")
        path = Path(uri) if not str(uri).startswith(("http://", "https://")) else None
        checksum = None
        if path and path.exists() and path.is_file():
            checksum = _sha256_file(path)

        asset_id = str(uuid.uuid4())
        with database.connect() as conn:
            if checksum:
                existing = conn.execute(
                    "SELECT id,license_status,metadata_json FROM assets WHERE asset_type=? AND checksum=? LIMIT 1",
                    (asset_type, checksum),
                ).fetchone()
                if existing:
                    existing_metadata = json.loads(existing["metadata_json"] or "{}")
                    content_ids = set(existing_metadata.get("content_ids") or [])
                    if existing_metadata.get("content_id"):
                        content_ids.add(existing_metadata["content_id"])
                    if content_id:
                        content_ids.add(str(content_id))
                    if content_ids:
                        existing_metadata["content_ids"] = sorted(content_ids)

                    # Rights are scoped to each content use. A checksum match
                    # proves byte identity, not that a later use has identical
                    # provenance or clearance. Never copy the first use's
                    # clearance onto a newly linked content item.
                    if content_id:
                        rights_by_content = existing_metadata.get("content_rights")
                        if not isinstance(rights_by_content, dict):
                            rights_by_content = {}
                            existing_metadata["content_rights"] = rights_by_content
                        incoming_rights = {
                            "license_status": license_status,
                            "rights_cleared": metadata.get("rights_cleared") is True and license_status == "commercial_ok",
                            "rights_basis": metadata.get("rights_basis"),
                            "third_party_content": bool(metadata.get("third_party_content", False)),
                            "third_party_rights_cleared": metadata.get("third_party_rights_cleared") is True,
                        }
                        previous = rights_by_content.get(str(content_id))
                        if isinstance(previous, dict):
                            incoming_rights["rights_cleared"] = (
                                previous.get("rights_cleared") is True and incoming_rights["rights_cleared"] is True
                            )
                            if not incoming_rights["rights_cleared"] and incoming_rights["license_status"] == "commercial_ok":
                                incoming_rights["license_status"] = "requires_review"
                        rights_by_content[str(content_id)] = incoming_rights

                    conn.execute(
                        "UPDATE assets SET metadata_json=? WHERE id=?",
                        (json.dumps(existing_metadata, sort_keys=True), existing["id"]),
                    )
                    return existing["id"]

            if content_id:
                metadata["content_rights"] = {
                    str(content_id): {
                        "license_status": license_status,
                        "rights_cleared": metadata.get("rights_cleared") is True and license_status == "commercial_ok",
                        "rights_basis": metadata.get("rights_basis"),
                        "third_party_content": bool(metadata.get("third_party_content", False)),
                        "third_party_rights_cleared": metadata.get("third_party_rights_cleared") is True,
                    }
                }

            conn.execute(
                """INSERT INTO assets
                   (id,asset_type,uri,checksum,license_status,metadata_json,created_at)
                   VALUES (?,?,?,?,?,?,datetime('now'))""",
                (asset_id, asset_type, str(uri), checksum, license_status,
                 json.dumps(metadata, sort_keys=True)),
            )
        return asset_id
