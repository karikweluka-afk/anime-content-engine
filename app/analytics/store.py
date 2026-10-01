import json
from datetime import datetime, timezone
from app.database.database import connect

class AnalyticsStore:
    def upsert_rows(self, channel_id, rows):
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with connect() as conn:
            for row in rows:
                video_id = row.get('video') or ''
                day = row.get('day') or row.get('date') or ''
                if not day:
                    continue
                conn.execute('''INSERT INTO youtube_analytics_daily
                    (channel_id,day,video_id,metrics_json,created_at,updated_at)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT(channel_id,day,video_id) DO UPDATE SET
                      metrics_json=excluded.metrics_json,updated_at=excluded.updated_at''',
                    (channel_id, day, video_id, json.dumps(row, sort_keys=True), now, now))
                count += 1
        return count

    def latest(self, channel_id, limit=100):
        with connect() as conn:
            rows = conn.execute('''SELECT * FROM youtube_analytics_daily
                WHERE channel_id=? ORDER BY day DESC, video_id LIMIT ?''',
                (channel_id, int(limit))).fetchall()
        return [dict(r) for r in rows]
