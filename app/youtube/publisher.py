from dataclasses import dataclass
from typing import Protocol
from datetime import datetime, timezone
from app.database import database
@dataclass
class PublishResult: external_id:str; status:str; url:str|None=None; raw:dict|None=None
class YouTubePublisher(Protocol):
    async def publish(self,video_path,metadata)->PublishResult: ...
class PublicationStore:
    def claim(self,content_item_id,platform='youtube'):
        import uuid,json
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            row=conn.execute('SELECT * FROM publications WHERE content_item_id=? AND platform=?',(content_item_id,platform)).fetchone()
            if row and row['status'] != 'failed':
                return dict(row)
            if row and row['status'] == 'failed':
                conn.execute("UPDATE publications SET status='publishing', metadata_json='{}' WHERE id=?", (row['id'],))
                return dict(conn.execute('SELECT * FROM publications WHERE id=?',(row['id'],)).fetchone())
            pid=str(uuid.uuid4())
            try:
                conn.execute('INSERT INTO publications(id,content_item_id,platform,status,created_at,metadata_json) VALUES (?,?,?,?,?,?)',(pid,content_item_id,platform,'publishing',now,'{}'))
            except __import__('sqlite3').IntegrityError:
                row = conn.execute('SELECT * FROM publications WHERE content_item_id=? AND platform=?',(content_item_id,platform)).fetchone()
                if row:
                    return dict(row)
                raise
            return dict(conn.execute('SELECT * FROM publications WHERE id=?',(pid,)).fetchone())
    def complete(self,publication_id,result:PublishResult):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute('UPDATE publications SET status=?,external_id=?,published_at=?,metadata_json=? WHERE id=?', (result.status,result.external_id,now,__import__('json').dumps(result.raw or {}),publication_id))
    def fail(self, publication_id, error):
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("UPDATE publications SET status='failed',metadata_json=? WHERE id=?", (__import__('json').dumps({'error': str(error), 'failed_at': now}), publication_id))
class MockYouTubePublisher:
    async def publish(self,video_path,metadata): return PublishResult('mock-video','published',raw={'video_path':str(video_path),'metadata':metadata})
