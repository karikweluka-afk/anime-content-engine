import asyncio, json
from datetime import date
from app.analytics.store import AnalyticsStore
from app.analytics.youtube import YouTubeAnalyticsClient
from app.database.database import connect, initialize
from app.youtube.publisher import PublicationStore
from app.scheduler.scheduler import Scheduler
from app.research.monitor import ReleaseMonitor
from app.research.adapters.rss import RSSReleaseAdapter


def test_analytics_store_upsert_and_latest(tmp_path):
    db=tmp_path/'db.sqlite'; initialize(db)
    import app.database.database as d
    old=d.DEFAULT_DB; d.DEFAULT_DB=db
    try:
        store=AnalyticsStore()
        rows=[{'day':'2026-09-28','video':'v1','views':10},{'day':'2026-09-28','video':'v2','views':20}]
        assert store.upsert_rows('ch',rows)==2
        rows[0]['views']=99
        assert store.upsert_rows('ch',rows)==2
        got=store.latest('ch')
        assert len(got)==2
        assert json.loads(got[0]['metrics_json'])['views'] in (99,20)
    finally: d.DEFAULT_DB=old


def test_analytics_response_mapping():
    class FakeOAuth:
        async def access_token(self): return 'token'
    class FakeClient:
        def __init__(self): self.calls=[]
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url,params=None,headers=None):
            self.calls.append((url,params,headers))
            class R:
                status_code=200
                def json(self): return {'columnHeaders':[{'name':'day'},{'name':'video'},{'name':'views'}],'rows':[['2026-09-28','v1',12]]}
            return R()
    fake=FakeClient()
    client=YouTubeAnalyticsClient(FakeOAuth())
    import app.analytics.youtube as mod
    old=mod.httpx.AsyncClient; mod.httpx.AsyncClient=lambda **kw: fake
    try:
        rows=asyncio.run(client.query_video_daily('ch',date(2026,9,28),date(2026,9,28)))
        assert rows==[{'day':'2026-09-28','video':'v1','views':12}]
        assert [call[1]['dimensions'] for call in fake.calls] == ['video', 'day,video']
    finally: mod.httpx.AsyncClient=old


def test_scheduler_recreation_does_not_duplicate_schedule(tmp_path):
    db=tmp_path/'db.sqlite'; initialize(db)
    import app.database.database as d
    old=d.DEFAULT_DB; d.DEFAULT_DB=db
    try:
        s=Scheduler(); s.register_interval('x','noop',{},60)
        s.register_interval('x','noop',{'v':1},120)
        with connect() as c:
            rows=c.execute('select name,interval_seconds,payload_json from schedules').fetchall()
        assert len(rows)==1 and rows[0]['interval_seconds']==120
    finally: d.DEFAULT_DB=old


def test_publication_claim_is_idempotent(tmp_path):
    db=tmp_path/'db.sqlite'; initialize(db)
    import app.database.database as d
    old=d.DEFAULT_DB; d.DEFAULT_DB=db
    try:
        with connect() as c:
            c.execute("insert into content_items(id,type,status,created_at,updated_at) values('c','short','ready',datetime('now'),datetime('now'))")
        p=PublicationStore(); a=p.claim('c'); b=p.claim('c')
        assert a['id']==b['id']
    finally: d.DEFAULT_DB=old
