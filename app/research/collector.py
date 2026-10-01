import hashlib
from datetime import datetime, timezone
from app.database.database import connect


class ResearchCollector:
    """Stores raw source material once and returns its stable source id."""

    def store(self, source_type, url, title, raw_text, metadata=None):
        checksum = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        metadata = metadata or {}

        with connect() as conn:
            existing = conn.execute(
                "SELECT id FROM sources WHERE checksum=? LIMIT 1",
                (checksum,),
            ).fetchone()
            if existing:
                return existing["id"]

            source_id = checksum[:32]
            conn.execute(
                """INSERT INTO sources
                (id,source_type,url,title,published_at,checksum,raw_text,metadata_json,created_at)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    source_id,
                    source_type,
                    url,
                    title,
                    metadata.get("published_at"),
                    checksum,
                    raw_text,
                    __import__("json").dumps(metadata),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            return source_id
