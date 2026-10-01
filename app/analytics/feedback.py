import json
import uuid
from datetime import datetime, timezone
from app.database.database import connect


def _rate(value, views):
    return float(value or 0) / float(views) if views else 0.0


class FeedbackEngine:
    """Deterministic, auditable performance feedback; no generative model is used for scoring."""
    def __init__(self, min_samples=3):
        self.min_samples = int(min_samples)

    def rebuild_content_performance(self, channel_id=None):
        params=[]
        where=''
        if channel_id:
            where=' AND a.channel_id=?'
            params.append(channel_id)
        with connect() as conn:
            rows=conn.execute(f"""SELECT p.content_item_id, p.external_id, a.channel_id,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.views') AS REAL),0)) views,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.likes') AS REAL),0)) likes,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.comments') AS REAL),0)) comments,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.shares') AS REAL),0)) shares,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.engagedViews') AS REAL),0)) engaged_views,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.estimatedMinutesWatched') AS REAL),0)) watch_minutes,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.subscribersGained') AS REAL),0)) subscribers_gained,
                    SUM(COALESCE(CAST(json_extract(a.metrics_json,'$.subscribersLost') AS REAL),0)) subscribers_lost,
                    COUNT(DISTINCT a.day) days_observed, MAX(a.day) last_day
                FROM publications p JOIN youtube_analytics_daily a ON a.video_id=p.external_id
                WHERE p.platform='youtube' AND p.status='published' {where}
                GROUP BY p.content_item_id,p.external_id,a.channel_id""",params).fetchall()
            now=datetime.now(timezone.utc).isoformat()
            for r in rows:
                d=dict(r); views=d['views'] or 0
                lr=_rate(d['likes'],views); cr=_rate(d['comments'],views); sr=_rate(d['shares'],views)
                score=(views ** 0.5) * (1 + 20*lr + 30*cr + 40*sr)
                confidence=min(1.0, d['days_observed']/7.0)
                conn.execute("""INSERT INTO content_performance
                    (content_id,video_id,channel_id,views,likes,comments,shares,engaged_views,watch_minutes,subscribers_gained,subscribers_lost,like_rate,comment_rate,share_rate,engagement_score,confidence,days_observed,last_day,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(content_id) DO UPDATE SET video_id=excluded.video_id,channel_id=excluded.channel_id,views=excluded.views,likes=excluded.likes,comments=excluded.comments,shares=excluded.shares,engaged_views=excluded.engaged_views,watch_minutes=excluded.watch_minutes,subscribers_gained=excluded.subscribers_gained,subscribers_lost=excluded.subscribers_lost,like_rate=excluded.like_rate,comment_rate=excluded.comment_rate,share_rate=excluded.share_rate,engagement_score=excluded.engagement_score,confidence=excluded.confidence,days_observed=excluded.days_observed,last_day=excluded.last_day,updated_at=excluded.updated_at""",
                    (d['content_item_id'],d['external_id'],d['channel_id'],d['views'],d['likes'],d['comments'],d['shares'],d['engaged_views'],d['watch_minutes'],d['subscribers_gained'],d['subscribers_lost'],lr,cr,sr,score,confidence,d['days_observed'],d['last_day'],now))
            return len(rows)

    def rebuild_strategy_metrics(self):
        with connect() as conn:
            rows=conn.execute("""SELECT cp.*,c.type,c.metadata_json,e.series_title,e.medium
                FROM content_performance cp JOIN content_items c ON c.id=cp.content_id
                LEFT JOIN release_events e ON e.id=c.source_event_id""").fetchall()
            buckets={}
            for r in rows:
                d=dict(r); meta=json.loads(d.get('metadata_json') or '{}')
                keys=[('format',d['type']),('medium',d.get('medium') or meta.get('medium') or 'unknown'),('series',d.get('series_title') or meta.get('series_title') or 'unknown')]
                for typ,label in keys:
                    key=f'{typ}:{label}'
                    b=buckets.setdefault((typ,key),{'label':label,'n':0,'views':0,'eng':0,'lr':0,'cr':0,'sr':0})
                    b['n']+=1; b['views']+=d['views']; b['eng']+=d['engagement_score']; b['lr']+=d['like_rate']; b['cr']+=d['comment_rate']; b['sr']+=d['share_rate']
            now=datetime.now(timezone.utc).isoformat()
            for (typ,key),b in buckets.items():
                n=b['n']; conn.execute("""INSERT INTO strategy_metrics
                    (strategy_key,strategy_type,label,sample_count,total_views,avg_views,avg_engagement,avg_like_rate,avg_comment_rate,avg_share_rate,confidence,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(strategy_key) DO UPDATE SET sample_count=excluded.sample_count,total_views=excluded.total_views,avg_views=excluded.avg_views,avg_engagement=excluded.avg_engagement,avg_like_rate=excluded.avg_like_rate,avg_comment_rate=excluded.avg_comment_rate,avg_share_rate=excluded.avg_share_rate,confidence=excluded.confidence,updated_at=excluded.updated_at""",
                    (key,typ,b['label'],n,b['views'],b['views']/n,b['eng']/n,b['lr']/n,b['cr']/n,b['sr']/n,min(1.0,n/max(1,self.min_samples)),now))
            return len(buckets)

    def generate_recommendations(self):
        with connect() as conn:
            rows=conn.execute('SELECT * FROM strategy_metrics WHERE sample_count>=?',(self.min_samples,)).fetchall()
            if not rows: return 0
            baseline=conn.execute('SELECT AVG(avg_engagement) v FROM strategy_metrics WHERE sample_count>=?',(self.min_samples,)).fetchone()['v'] or 0
            now=datetime.now(timezone.utc).isoformat(); count=0
            for r in rows:
                score=(r['avg_engagement']/(baseline or 1.0))*r['confidence']
                action='increase_exposure' if score>=1.15 else ('reduce_exposure' if score<=0.85 else 'maintain')
                rationale=f"{r['sample_count']} observed items; average engagement score {r['avg_engagement']:.3f} versus qualified-strategy baseline {baseline:.3f}."
                conn.execute("""INSERT INTO feedback_recommendations(id,strategy_type,strategy_key,label,action,rationale,score,sample_count,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(strategy_type,strategy_key) DO UPDATE SET label=excluded.label,action=excluded.action,rationale=excluded.rationale,score=excluded.score,sample_count=excluded.sample_count,created_at=excluded.created_at""",
                    (str(uuid.uuid4()),r['strategy_type'],r['strategy_key'],r['label'],action,rationale,score,r['sample_count'],now)); count+=1
            return count

    def run(self, channel_id=None):
        return {'content_rows':self.rebuild_content_performance(channel_id),'strategies':self.rebuild_strategy_metrics(),'recommendations':self.generate_recommendations()}

    def recommendations(self, limit=50):
        with connect() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM feedback_recommendations ORDER BY score DESC,sample_count DESC LIMIT ?', (int(limit),)).fetchall()]
