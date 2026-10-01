import asyncio, sqlite3, time
from pathlib import Path
from app.database import database
from app.database.database import initialize
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.base import ProviderAdapter, ProviderResult, ProviderError
from app.providers.adapters.mock import MockProvider
from app.queue.queue import JobQueue
from app.queue.worker import Worker
from app.production.pipeline import ProductionPipeline, PipelineItem
from app.production.state import ProductionState
from app.production.orchestrator import ProductionOrchestrator
from app.providers.tts.mock import MockTTS
from app.production.subtitles import _timestamp


def setup_db(tmp_path, monkeypatch):
    db=tmp_path/'db.sqlite'; monkeypatch.setattr(database,'DEFAULT_DB',db); initialize(db); return db


def test_foreign_keys_enabled_every_connection(tmp_path, monkeypatch):
    db=setup_db(tmp_path,monkeypatch)
    with database.connect(db) as c:
        assert c.execute('PRAGMA foreign_keys').fetchone()[0]==1
        try:
            c.execute("INSERT INTO provider_capacity(provider_id,updated_at) VALUES('ghost','x')")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError('foreign key enforcement is off')


def test_atomic_provider_reservation(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); r=ProviderRegistry(); r.register('p','llm','mock',['text'],license_status='commercial_ok'); r.set_capacity('p',remaining=3,limit_value=3,health='healthy')
    router=ResourceRouter(r); adapter=MockProvider('p'); router.attach('p',adapter)
    async def run(): return await asyncio.gather(*[router.execute('text',{}) for _ in range(10)],return_exceptions=True)
    results=asyncio.run(run()); assert sum(not isinstance(x,Exception) for x in results)==3; assert adapter.calls==3; assert r.get('p')['remaining']==0


def test_capacity_patch_preserves_quota(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); r=ProviderRegistry(); r.register('p','x','mock',['x'],license_status='commercial_ok'); r.set_capacity('p',remaining=5,limit_value=5,reset_at='2099-01-01T00:00:00+00:00',health='healthy'); r.set_capacity('p',health='degraded',last_error='oops'); x=r.get('p'); assert x['remaining']==5 and x['limit_value']==5 and x['reset_at'].startswith('2099')


def test_quota_resets(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); r=ProviderRegistry(); r.register('p','x','mock',['x'],license_status='commercial_ok'); r.set_capacity('p',remaining=0,limit_value=2,reset_at='2000-01-01T00:00:00+00:00',health='degraded'); assert len(r.available('x'))==1; assert r.get('p')['remaining']==2


def test_retryable_flag_respected(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); q=JobQueue(); jid=q.enqueue('X',{},max_attempts=5); job=q.claim()
    class E(Exception):
        retryable=False
    async def h(_): raise E('permanent')
    w=Worker(queue=q); w.register('X',h); asyncio.run(w._process(job)); assert q.get(jid)['status']=='failed'


def test_worker_heartbeat_prevents_recovery(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); q=JobQueue(); jid=q.enqueue('X',{}); job=q.claim(lease_seconds=60); assert q.heartbeat(jid,60); assert q.recover_stale(stale_minutes=0)==0; assert q.get(jid)['status']=='running'


def test_pipeline_persists(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); p=ProductionPipeline(); x=p.load('abc'); p.transition(x,ProductionState.RESEARCHED); y=p.load('abc'); assert y.state==ProductionState.RESEARCHED


def test_content_path_traversal_rejected(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); r=ProviderRegistry(); r.register('tts','tts','mock',['speech_synthesis'],license_status='commercial_ok'); r.set_capacity('tts',remaining=5,health='healthy'); router=ResourceRouter(r); router.attach('tts',MockTTS('tts')); o=ProductionOrchestrator(router=router,work_dir=tmp_path/'work')
    with __import__('pytest').raises(ValueError): asyncio.run(o.synthesize_script('../escape','hello'))


def test_asset_types_are_part_of_dedupe(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); from app.production.assets import AssetStore; p=tmp_path/'x'; p.write_bytes(b'abc'); a=AssetStore(); x=a.register('audio',p); y=a.register('video',p); assert x!=y


def test_srt_rollover(): assert _timestamp(59.9996)=='00:01:00,000'

def test_official_monitor_first_run_baselines(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch)
    import app.research.adapters.official_page as m
    class Resp:
        text='<html><body>Chapter 100</body></html>'
        def raise_for_status(self): pass
    class Client:
        def __init__(self,*a,**k): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url): return Resp()
    monkeypatch.setattr(m.httpx,'AsyncClient',Client)
    a=m.OfficialReleasePageAdapter('baseline-test','https://x','manga','x','X')
    assert asyncio.run(a.poll())==[]
    Resp.text='<html><body>Chapter 101</body></html>'
    assert asyncio.run(a.poll())[0].number==101


def test_rss_namespace_and_decimal():
    import asyncio
    import app.research.adapters.rss as m
    class Resp:
        text='<rss xmlns="urn:x"><channel><item><title>Chapter 99.5</title></item></channel></rss>'
        def raise_for_status(self): pass
    class Client:
        def __init__(self,*a,**k): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def get(self,url): return Resp()
    old=m.httpx.AsyncClient; m.httpx.AsyncClient=Client
    try:
        e=asyncio.run(m.RSSReleaseAdapter('x','https://x','manga','s','S').poll()); assert e[0].number==99.5
    finally: m.httpx.AsyncClient=old


def test_anilist_catchup_is_bounded(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch)
    import app.research.adapters.anilist as m
    class Resp:
        def raise_for_status(self): pass
        def json(self): return {'data':{'Media':{'id':1,'title':{'english':'T'},'type':'ANIME','episodes':1000,'chapters':None,'status':'RELEASING','nextAiringEpisode':None}}}
    class Client:
        def __init__(self,*a,**k): pass
        async def __aenter__(self): return self
        async def __aexit__(self,*a): pass
        async def post(self,*a,**k): return Resp()
    monkeypatch.setattr(m.httpx,'AsyncClient',Client)
    a=m.AniListAdapter(1,'anime',series_title='T',max_catchup=7)
    # establish baseline at zero then force a jump via persisted state
    with database.connect() as c: c.execute("INSERT INTO monitor_state(adapter_id,state_json,updated_at) VALUES(?,?,datetime('now'))",(a.state_key,'{"last_count":0}'))
    events=asyncio.run(a.poll()); assert len(events)==7 and events[-1].number==7

def test_usage_ledger_records_reservation_and_result(tmp_path, monkeypatch):
    setup_db(tmp_path,monkeypatch); r=ProviderRegistry(); r.register('p','llm','mock',['text'],license_status='commercial_ok'); r.set_capacity('p',remaining=1,health='healthy'); rt=ResourceRouter(r); rt.attach('p',MockProvider('p'))
    asyncio.run(rt.execute('text',{'job_id':'j1','content_id':'c1'}))
    with database.connect() as c:
        row=c.execute('SELECT * FROM provider_usage').fetchone()
        assert row['provider_id']=='p' and row['success']==1 and row['units']==1
