import json
from app.database.database import connect
from app.analytics.store import AnalyticsStore
from app.analytics.feedback import FeedbackEngine

def seed(content_id, title, typ, video, series, medium):
    with connect() as c:
        c.execute("INSERT INTO release_events(id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))",(f'e-{content_id}',f'k-{content_id}',medium,series,series,'episode',1,title,json.dumps({'medium':medium,'series_title':series})))
        c.execute("INSERT INTO content_items(id,type,title,status,source_event_id,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,datetime('now'),datetime('now'))",(content_id,typ,title,'published',f'e-{content_id}',json.dumps({'medium':medium}),))
        c.execute("INSERT INTO publications(id,content_item_id,platform,external_id,status,published_at,created_at) VALUES(?,?,?,?,?,?,datetime('now'))",(f'p-{content_id}',content_id,'youtube',video,'published',"2026-09-29"))

def test_feedback_aggregates_and_recommends():
    seed('c1','A','episode_summary','v1','One Piece','anime'); seed('c2','B','episode_summary','v2','One Piece','anime'); seed('c3','C','chapter_summary','v3','JJK','manga')
    AnalyticsStore().upsert_rows('chan',[{'video':'v1','day':'2026-09-28','views':1000,'likes':100,'comments':20,'shares':10},{'video':'v2','day':'2026-09-28','views':900,'likes':90,'comments':10,'shares':5},{'video':'v3','day':'2026-09-28','views':100,'likes':2,'comments':1,'shares':0}])
    result=FeedbackEngine(min_samples=2).run('chan')
    assert result['content_rows']==3 and result['strategies']==6 and result['recommendations']==3
    assert all(r['action'] in {'increase_exposure','reduce_exposure','maintain'} for r in FeedbackEngine(min_samples=2).recommendations())

def test_feedback_is_idempotent():
    seed('c1','A','episode_summary','v1','One Piece','anime')
    AnalyticsStore().upsert_rows('chan',[{'video':'v1','day':'2026-09-28','views':100,'likes':10}])
    e=FeedbackEngine(min_samples=1); e.run('chan'); e.run('chan')
    with connect() as c:
        assert c.execute('select count(*) n from content_performance').fetchone()['n']==1
        assert c.execute('select count(*) n from strategy_metrics').fetchone()['n']==3
        assert c.execute('select count(*) n from feedback_recommendations').fetchone()['n']==3


def test_feedback_policy_is_deterministic_and_persisted_into_planning():
    from app.content.planner import ContentPlanner, FeedbackPolicy
    from app.research.store import EventStore
    from app.research.models import ReleaseEvent
    from datetime import datetime, timezone

    store = EventStore()
    for i in range(4):
        store.insert(ReleaseEvent(
            source='anime', external_id=f'ep{i}', medium='anime', series_id='one',
            series_title='One Piece', event_type='episode', number=i + 1,
            title=f'Episode {i + 1}', url=f'https://example.test/{i}',
            published_at=datetime.now(timezone.utc), metadata={'medium':'anime','series_title':'One Piece'}
        ))
    # Seed strong series performance recommendation.
    seed('c1','old','episode_summary','v1','One Piece','anime')
    seed('c2','old2','episode_summary','v2','One Piece','anime')
    AnalyticsStore().upsert_rows('chan', [
        {'video':'v1','day':'2026-09-28','views':1000,'likes':200,'comments':50,'shares':20},
        {'video':'v2','day':'2026-09-28','views':1000,'likes':200,'comments':50,'shares':20},
    ])
    FeedbackEngine(min_samples=2).run('chan')
    p = ContentPlanner(store, FeedbackPolicy())
    ranked1 = p.rank_recent(10)
    ranked2 = p.rank_recent(10)
    assert [x['id'] for x in ranked1] == [x['id'] for x in ranked2]
    assert all('feedback' in x and 'priority' in x for x in ranked1)
    ids = p.plan_recent(10)
    assert len(ids) == 4
    with connect() as c:
        rows = c.execute("select priority,metadata_json from content_items where title like 'Episode %' order by title").fetchall()
        assert all(r['priority'] >= 90 for r in rows)
        assert all('feedback' in json.loads(r['metadata_json']) for r in rows)


def test_feedback_reduce_signal_can_lower_specific_series_priority():
    from app.content.planner import FeedbackPolicy
    with connect() as c:
        c.execute("INSERT INTO feedback_recommendations(id,strategy_type,strategy_key,label,action,rationale,score,sample_count,created_at) VALUES(?,?,?,?,?,?,?,?,datetime('now'))",('bad-series','series','series:Weak Series','Weak Series','reduce_exposure','x',0.60,20))
        c.execute("INSERT INTO feedback_recommendations(id,strategy_type,strategy_key,label,action,rationale,score,sample_count,created_at) VALUES(?,?,?,?,?,?,?,?,datetime('now'))",('fmt','format','format:episode_summary','episode_summary','increase_exposure','x',1.40,20))
    p=FeedbackPolicy()
    scored=p.score_event({'id':'weak-event','metadata_json':json.dumps({'medium':'anime','series_title':'Weak Series'})})
    assert scored['adjustment'] < 0
