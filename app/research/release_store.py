import hashlib
import json
import uuid
from app.database.database import connect
from app.research.models import ReleaseEvent

class ReleaseStore:
    """Canonical release-event store with many source records per event."""
    def __init__(self, connect_fn=None):
        self.connect = connect_fn or connect

    def insert(self, event: ReleaseEvent) -> tuple[bool, str]:
        logical_key = event.dedupe_key()
        source_checksum = hashlib.sha256(
            json.dumps({
                'source': event.source, 'external_id': event.external_id,
                'url': event.url, 'title': event.title,
                'published_at': event.published_at.isoformat() if event.published_at else None,
            }, sort_keys=True).encode()
        ).hexdigest()
        source_id = str(uuid.uuid4())
        with self.connect() as conn:
            existing_source = conn.execute(
                'SELECT id FROM sources WHERE checksum=? LIMIT 1', (source_checksum,)
            ).fetchone()
            if existing_source:
                source_id = existing_source['id']
            else:
                conn.execute(
                    '''INSERT INTO sources
                    (id,source_type,url,title,published_at,checksum,raw_text,metadata_json,created_at)
                    VALUES (?,?,?,?,?,?,?,?,datetime('now'))''',
                    (source_id, event.source, event.url, event.title or event.series_title,
                     event.published_at.isoformat() if event.published_at else None,
                     source_checksum, None, json.dumps({**event.metadata,
                        'external_id':event.external_id,'medium':event.medium,
                        'series_id':event.series_id,'series_title':event.series_title,
                        'event_type':event.event_type,'number':event.number}),),
                )
            row = conn.execute('SELECT id FROM release_events WHERE dedupe_key=?', (logical_key,)).fetchone()
            is_new = row is None
            event_id = row['id'] if row else str(uuid.uuid4())
            if is_new:
                conn.execute(
                    '''INSERT INTO release_events
                    (id,dedupe_key,medium,series_id,series_title,event_type,number,title,published_at,metadata_json,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,datetime('now'))''',
                    (event_id, logical_key, event.medium, event.series_id, event.series_title,
                     event.event_type, event.number, event.title,
                     event.published_at.isoformat() if event.published_at else None,
                     json.dumps(event.metadata)),
                )
            conn.execute(
                '''INSERT OR IGNORE INTO release_event_sources(release_event_id,source_id)
                   VALUES (?,?)''', (event_id, source_id)
            )
            required_raw = event.metadata.get('required_official_sources')
            if required_raw is None:
                return is_new, event_id
            required = max(1, int(required_raw))
            rows = conn.execute(
                """SELECT DISTINCT json_extract(s.metadata_json, '$.provider') AS provider
                   FROM release_event_sources res JOIN sources s ON s.id=res.source_id
                   WHERE res.release_event_id=? AND json_extract(s.metadata_json, '$.source_role') LIKE 'official_%'""", (event_id,)
            ).fetchall()
            providers = {r['provider'] for r in rows if r['provider']}
            count = len(providers)
            status = 'confirmed' if count >= required else 'pending_confirmation'
            conn.execute(
                '''INSERT INTO release_event_verification
                   (release_event_id,required_sources,distinct_official_sources,status,last_checked_at)
                   VALUES (?,?,?,?,datetime('now'))
                   ON CONFLICT(release_event_id) DO UPDATE SET
                     required_sources=MAX(release_event_verification.required_sources, excluded.required_sources),
                     distinct_official_sources=excluded.distinct_official_sources,
                     status=excluded.status, last_checked_at=excluded.last_checked_at''',
                (event_id, required, count, status)
            )
        return is_new, event_id

    def verification(self, event_id):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM release_event_verification WHERE release_event_id=?', (event_id,)).fetchone()
            return dict(row) if row else None

    def is_publishable_release(self, event_id):
        row = self.verification(event_id)
        return not row or row['status'] == 'confirmed'
