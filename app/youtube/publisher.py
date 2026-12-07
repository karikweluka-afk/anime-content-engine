from dataclasses import dataclass
from typing import Protocol
from datetime import datetime, timezone
from app.database import database
@dataclass
class PublishResult: external_id:str; status:str; url:str|None=None; raw:dict|None=None
class YouTubePublisher(Protocol):
    async def publish(self,video_path,metadata)->PublishResult: ...
class PublicationStore:
    def claim(self, content_item_id, platform='youtube'):
        import uuid
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            # Serialize publication claims so two workers cannot both decide
            # that an absent/failed publication is safe to upload.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                'SELECT * FROM publications WHERE content_item_id=? AND platform=?',
                (content_item_id, platform),
            ).fetchone()
            if row:
                if row['status'] != 'failed':
                    result = dict(row)
                    conn.execute("COMMIT")
                    result["_claimed_new"] = False
                    return result
                conn.execute(
                    "UPDATE publications SET status='publishing', metadata_json='{}' WHERE id=? AND status='failed'",
                    (row['id'],),
                )
                result = dict(conn.execute(
                    'SELECT * FROM publications WHERE id=?', (row['id'],)
                ).fetchone())
                conn.execute("COMMIT")
                result["_claimed_new"] = True
                return result

            publication_id = str(uuid.uuid4())
            conn.execute(
                'INSERT INTO publications(id,content_item_id,platform,status,created_at,metadata_json) VALUES (?,?,?,?,?,?)',
                (publication_id, content_item_id, platform, 'publishing', now, '{}'),
            )
            result = dict(conn.execute(
                'SELECT * FROM publications WHERE id=?', (publication_id,)
            ).fetchone())
            conn.execute("COMMIT")
            result["_claimed_new"] = True
            return result

    def complete(self,publication_id,result:PublishResult):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute('UPDATE publications SET status=?,external_id=?,published_at=?,metadata_json=? WHERE id=?', (result.status,result.external_id,now,__import__('json').dumps(result.raw or {}),publication_id))
    def fail(self, publication_id, error):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("UPDATE publications SET status='failed',metadata_json=? WHERE id=?", (__import__('json').dumps({'error': str(error), 'failed_at': now}), publication_id))

    def mark_unknown(self, publication_id, error):
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            row = conn.execute("SELECT metadata_json FROM publications WHERE id=?", (publication_id,)).fetchone()
            metadata = __import__("json").loads(row["metadata_json"] or "{}") if row else {}
            metadata.update({
                "outcome_unknown": True,
                "error": str(error),
                "reconciliation_required_at": now,
            })
            conn.execute(
                "UPDATE publications SET metadata_json=? WHERE id=? AND status='publishing'",
                (__import__("json").dumps(metadata, sort_keys=True), publication_id),
            )
class MockYouTubePublisher:
    async def publish(self,video_path,metadata): return PublishResult('mock-video','published',raw={'video_path':str(video_path),'metadata':metadata})
