from app.research.release_store import ReleaseStore
from app.database.database import connect

class EventStore(ReleaseStore):
    """Backward-compatible event store facade."""
    def __init__(self):
        super().__init__(connect_fn=connect)
    def insert(self, event):
        return super().insert(event)[0]

    def recent(self, limit=50):
        from app.database.database import connect
        import json
        with connect() as conn:
            rows = conn.execute('''
                SELECT re.id AS event_id, re.*, s.id AS source_id, s.url AS source_url,
                       s.title AS source_title, s.source_type
                FROM release_events re
                JOIN release_event_sources res ON res.release_event_id=re.id
                JOIN sources s ON s.id=res.source_id
                WHERE re.medium IN ('anime','manga')
                GROUP BY re.id
                ORDER BY re.created_at DESC LIMIT ?''', (limit,)).fetchall()
        out=[]
        for r in rows:
            meta=json.loads(r['metadata_json'] or '{}')
            meta.update({'medium':r['medium'],'series_id':r['series_id'],
                         'series_title':r['series_title'],'event_type':r['event_type'],
                         'number':r['number'],'release_event_id':r['event_id']})
            out.append({'id':r['event_id'],'title':r['title'] or r['series_title'],
                        'url':r['source_url'],'source_type':r['source_type'],
                        'published_at':r['published_at'],'metadata_json':json.dumps(meta)})
        return out
