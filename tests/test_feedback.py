import json
from app.database.database import connect
from app.analytics.store import AnalyticsStore
from app.analytics.feedback import FeedbackEngine, _normalized_performance_signal

def seed(content_id, title, typ, video, series, medium):
    with connect() as c:
        c.execute("INSERT INTO release_events(id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))",(f'e-{content_id}',f'k-{content_id}',medium,series,series,'episode',1,title,json.dumps({'medium':medium,'series_title':series})))
        c.execute("INSERT INTO content_items(id,type,title,status,source_event_id,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,datetime('now'),datetime('now'))",(content_id,typ,title,'published',f'e-{content_id}',json.dumps({'medium':medium}),))
        c.execute("INSERT INTO publications(id,content_item_id,platform,external_id,status,published_at,created_at) VALUES(?,?,?,?,?,?,datetime('now'))",(f'p-{content_id}',content_id,'youtube',video,'published',"2026-09-29"))



def test_normalized_signal_ignores_malformed_and_non_finite_metrics():
    row = {
        "views": "not-a-number", "engaged_views": float("nan"),
        "avg_view_percentage": "bad", "impression_ctr": float("inf"),
        "retention_10": "broken", "retention_25": float("nan"),
        "like_rate": "bad", "comment_rate": None, "share_rate": float("inf"),
    }
    score = _normalized_performance_signal(row)
    assert score == 1.0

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
        c.execute("INSERT INTO feedback_recommendations(id,strategy_type,strategy_key,label,action,rationale,score,sample_count,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))",('bad-series','series','series:Weak Series','Weak Series','reduce_exposure','x',0.60,20,1.0))
        c.execute("INSERT INTO feedback_recommendations(id,strategy_type,strategy_key,label,action,rationale,score,sample_count,created_at) VALUES(?,?,?,?,?,?,?,?,datetime('now'))",('fmt','format','format:episode_summary','episode_summary','increase_exposure','x',1.40,20))
    p=FeedbackPolicy()
    scored=p.score_event({'id':'weak-event','metadata_json':json.dumps({'medium':'anime','series_title':'Weak Series'})})
    assert scored['adjustment'] < 0


def test_retention_and_discovery_are_stored_as_separate_video_signals():
    store = AnalyticsStore()
    store.upsert_retention_rows("chan", "v-retain", [
        {"elapsedVideoTimeRatio": 0.5, "audienceWatchRatio": 0.62, "relativeRetentionPerformance": 0.71,
         "startedWatching": 80, "stoppedWatching": 20, "totalSegmentImpressions": 100},
        {"elapsedVideoTimeRatio": 0.9, "audienceWatchRatio": 0.25, "relativeRetentionPerformance": 0.55,
         "startedWatching": 30, "stoppedWatching": 10, "totalSegmentImpressions": 40},
    ])
    store.upsert_discovery_rows("chan", "v-retain", [
        {"insightTrafficSourceType": "SHORTS", "views": 800, "estimatedMinutesWatched": 320},
        {"insightTrafficSourceType": "YT_SEARCH", "views": 200, "estimatedMinutesWatched": 90},
    ])
    curve = store.retention_curve("chan", "v-retain")
    discovery = store.discovery_breakdown("chan", "v-retain")
    assert [row["elapsed_ratio"] for row in curve] == [0.5, 0.9]
    assert curve[0]["relative_retention_performance"] == 0.71
    assert discovery[0]["traffic_source"] == "SHORTS"
    assert sum(row["views"] for row in discovery) == 1000


def test_performance_breakdown_uses_ctr_watch_percentage_and_retention(monkeypatch):
    seed("retained", "Retention test", "animated_comedy_short", "v-retained", "DEAD SERVER", "original")
    store = AnalyticsStore()
    store.upsert_rows("chan", [{
        "video": "v-retained", "day": "2026-09-28", "views": 1000, "engagedViews": 850,
        "likes": 100, "comments": 20, "shares": 10, "estimatedMinutesWatched": 400,
        "averageViewDuration": 24, "averageViewPercentage": 72,
        "impressions": 5000, "impressionClickThroughRate": 0.08,
        "subscribersGained": 12, "subscribersLost": 1,
    }])
    store.upsert_retention_rows("chan", "v-retained", [
        {"elapsedVideoTimeRatio": 0.1, "relativeRetentionPerformance": 0.92},
        {"elapsedVideoTimeRatio": 0.25, "relativeRetentionPerformance": 0.84},
        {"elapsedVideoTimeRatio": 0.5, "relativeRetentionPerformance": 0.77},
        {"elapsedVideoTimeRatio": 0.75, "relativeRetentionPerformance": 0.68},
        {"elapsedVideoTimeRatio": 0.9, "relativeRetentionPerformance": 0.61},
    ])
    store.upsert_segments("chan", "v-retained", "subscribedStatus", [
        {"subscribedStatus": "SUBSCRIBED", "views": 400, "engagedViews": 350},
        {"subscribedStatus": "UNSUBSCRIBED", "views": 600, "engagedViews": 500},
    ])
    monkeypatch.setenv("FEEDBACK_MIN_CONFIDENCE", "0")
    engine = FeedbackEngine(min_samples=1)
    result = engine.run("chan")
    with connect() as c:
        row = c.execute("SELECT * FROM content_performance WHERE content_id='retained'").fetchone()
    assert row["impressions"] == 5000
    assert row["impression_ctr"] == 0.08
    assert row["avg_view_percentage"] == 72
    assert row["retention_10"] == 0.92
    assert row["retention_25"] == 0.84
    assert row["retention_50"] == 0.77
    assert row["retention_75"] == 0.68
    assert row["retention_90"] == 0.61
    breakdown = json.loads(row["analysis_json"])
    assert breakdown["reach"]["impression_ctr"] == 0.08
    assert breakdown["watch"]["retention_points"] == 5
    assert len(breakdown["retention_curve"]) == 5
    assert breakdown["audience_segments"][0]["segment_type"] == "subscribedStatus"
    assert result["report"]["metric_coverage"]["retention_curve_videos"] == 1
    guidance = engine.guidance_for(content_type="animated_comedy_short")
    assert any("midpoint" in item.lower() for item in guidance)
    assert any("final beat" in item.lower() for item in guidance)


def test_per_video_report_exposes_dead_server_characters_factions_abilities_and_scene_facets():
    seed("dead-server-1", "Ruin Robs the Holy Treasury", "animated_comedy_short", "v-dead-1", "DEAD SERVER", "original")
    episode = {
        "scenes": [{
            "theme": "holy hypocrisy", "trope": "rescue mission subversion",
            "animation": {
                "background": "cathedral",
                "characters": [
                    {"name":"Ruin","action":"cast","ability":"Soul Drain"},
                    {"name":"Radiant Champion","action":"attack","ability":"Divine Smite"},
                ],
            },
        }],
    }
    with connect() as conn:
        conn.execute(
            "UPDATE content_items SET metadata_json=? WHERE id=?",
            (json.dumps({"series":"DEAD SERVER","episode_number":1,"episode":episode}), "dead-server-1"),
        )
    store = AnalyticsStore()
    store.upsert_rows("chan", [{
        "video":"v-dead-1","day":"2026-12-10","views":250,"likes":30,"comments":4,"shares":8,
    }])
    from app.analytics.reporting import normalize_reporting_segments
    store.upsert_reporting_segments("chan", normalize_reporting_segments("channel_traffic_source_a3", [{
        "date":"2026-12-10","channel_id":"chan","video_id":"v-dead-1",
        "traffic_source_type":"5","traffic_source_detail":"dark anime search","views":"40",
    }], "chan"))
    report = FeedbackEngine(min_samples=1).run("chan")["report"]
    video = next(item for item in report["videos"] if item["content_id"] == "dead-server-1")
    assert video["characters"] == ["Radiant Champion", "Ruin"]
    assert video["factions"] == ["holy_order", "undead"]
    assert video["abilities"] == ["Divine Smite", "Soul Drain"]
    assert video["animation_actions"] == ["attack", "cast"]
    assert video["backgrounds"] == ["cathedral"]
    assert video["themes"] == ["holy hypocrisy"]
    assert video["tropes"] == ["rescue mission subversion"]
    assert video["daily_activity"][0]["views"] == 250
    assert video["reporting_segments"]["traffic_source"][0]["metrics"]["views"] == 40
    assert any(row["strategy_type"] == "faction" and "undead" in row["strategy_key"] for row in report["strategy_cohorts"])
    assert any(row["strategy_type"] == "ability" and "Soul Drain" in row["strategy_key"] for row in report["strategy_cohorts"])


def test_per_video_report_includes_published_uploads_before_first_analytics_row():
    seed("waiting-analytics", "New Upload", "episode_summary", "v-waiting", "DEAD SERVER", "anime")
    report = FeedbackEngine(min_samples=1).report("chan")
    assert report["total_videos"] == 1
    assert report["video_count"] == 1
    video = report["videos"][0]
    assert video["video_id"] == "v-waiting"
    assert video["views"] == 0
    assert video["watch_minutes"] == 0
    assert video["average_view_duration"] == 0
    assert video["average_view_percentage"] == 0
    assert video["like_rate"] == 0
    assert video["daily_activity"] == []
    assert video["reporting_segments"] == {}


def test_per_video_report_paginates_all_published_uploads():
    seed("page-one", "Page One", "episode_summary", "v-page-1", "DEAD SERVER", "anime")
    seed("page-two", "Page Two", "episode_summary", "v-page-2", "DEAD SERVER", "anime")
    seed("page-three", "Page Three", "episode_summary", "v-page-3", "DEAD SERVER", "anime")
    engine = FeedbackEngine(min_samples=1)
    first = engine.report("chan", limit=2)
    second = engine.report("chan", limit=2, offset=first["next_offset"])
    assert first["total_videos"] == 3
    assert first["video_count"] == 2
    assert first["next_offset"] == 2
    assert second["video_count"] == 1
    assert second["next_offset"] is None
    assert len({item["video_id"] for item in first["videos"] + second["videos"]}) == 3


def test_strategy_quality_score_is_independent_of_raw_view_volume():
    low_reach = {
        "views":100, "engaged_views":70, "likes":10, "comments":2, "shares":1,
        "like_rate":0.10, "comment_rate":0.02, "share_rate":0.01,
        "avg_view_percentage":80, "impression_ctr":0.05,
        "retention_10":0.9, "retention_25":0.8, "retention_50":0.7,
        "retention_75":0.6, "retention_90":0.5,
    }
    high_reach = {
        **low_reach, "views":10000, "engaged_views":7000,
        "likes":1000, "comments":200, "shares":100,
    }
    assert _normalized_performance_signal(low_reach) == _normalized_performance_signal(high_reach)

def test_feedback_confidence_env_fails_back_to_safe_default(monkeypatch):
    monkeypatch.setenv("FEEDBACK_MIN_CONFIDENCE", "not-a-number")
    assert FeedbackEngine().min_confidence == 0.25
    monkeypatch.setenv("FEEDBACK_MIN_CONFIDENCE", "nan")
    assert FeedbackEngine().min_confidence == 0.25
