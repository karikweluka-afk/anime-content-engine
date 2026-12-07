import asyncio
import json
from datetime import datetime, timezone, timedelta

from app.database.database import connect
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.base import ProviderAdapter, ProviderResult
from app.research.researcher import ResearchEngine
from app.research.source_fetcher import SourceFetcher
import httpx
from app.scripts.generator import ScriptEngine
from app.scheduler.scheduler import Scheduler


class StaticProvider(ProviderAdapter):
    def __init__(self, output): self.output=output; self.calls=0
    async def execute(self, capability, payload):
        self.calls += 1
        return ProviderResult(self.output, usage=1)


def test_interval_scheduler_persists_and_enqueues_due_jobs():
    s=Scheduler()
    s.register_interval('heartbeat-job','HEARTBEAT',{'x':1},60,start_at=datetime.now(timezone.utc)-timedelta(seconds=1))
    first=s.run_due(); assert len(first)==1
    assert s.run_due()==[]
    with connect() as c:
        row=c.execute('select last_run_at,next_run_at from schedules where name=?',('heartbeat-job',)).fetchone()
        assert row['last_run_at'] and row['next_run_at']


def test_research_engine_collects_and_links_sources():
    r=ProviderRegistry(); r.register('search','search','mock',['web_search'],license_status='commercial_ok'); r.set_capacity('search',remaining=5,health='healthy')
    router=ResourceRouter(r); router.attach('search',StaticProvider([{'title':'Chapter report','url':'https://example.test/ch1','description':'Luffy reaches the island.'}]))
    with connect() as c:
        c.execute("insert into release_events(id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at) values(?,?,?,?,?,?,?,?,?,datetime('now'))",('ev','m:s:chapter:1','manga','s','One Piece','chapter',1,'Chapter 1','{}'))
    def handler(request):
        return httpx.Response(200, headers={'content-type':'text/html'}, text='<html><title>Chapter report</title><p>Luffy reaches the island.</p></html>', request=request)
    fetcher=SourceFetcher(transport=httpx.MockTransport(handler))
    result=asyncio.run(ResearchEngine(router, fetcher=fetcher).research('ev'))
    assert len(result['source_ids'])==1
    with connect() as c:
        assert c.execute('select count(*) from release_event_sources where release_event_id=?',('ev',)).fetchone()[0]==1


def test_script_engine_persists_revision():
    r=ProviderRegistry(); r.register('llm','llm','mock',['text_generation'],license_status='commercial_ok'); r.set_capacity('llm',remaining=5,health='healthy')
    router=ResourceRouter(r); text='This is a sufficiently long narration about the latest chapter. It explains the important events, the central conflict, and why the ending matters for the story going forward. The goal is to provide a concise but useful recap for viewers without inventing dialogue or unsupported details. The chapter opens with the characters confronting a new obstacle, and the situation quickly becomes more dangerous as their plans begin to fall apart. A key decision changes the direction of the conflict, while several details establish what may happen next. The final sequence raises the stakes and gives the audience a clear reason to watch the next chapter. Everything described here is presented as a recap of the supplied evidence rather than invented dialogue.'
    router.attach('llm',StaticProvider(text))
    with connect() as c:
        c.execute("insert into release_events(id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at) values(?,?,?,?,?,?,?,?,?,datetime('now'))",('ev','m:s:chapter:1','manga','s','One Piece','chapter',1,'Chapter 1','{}'))
        c.execute("insert into content_items(id,type,title,status,source_event_id,spoiler_level,metadata_json,created_at,updated_at) values(?,?,?,?,?,?,?,datetime('now'),datetime('now'))",('c','chapter_summary','Chapter 1','planned','ev',1,'{}'))
    out=asyncio.run(ScriptEngine(router).generate({'id':'c'}))
    assert out['revision']==1
    with connect() as c:
        row=c.execute('select revision,narration from script_drafts where content_id=?',('c',)).fetchone()
        assert row['revision']==1 and row['narration']==text



def test_calendar_monthly_schedule_advances_to_first_day_of_next_month():
    scheduler = Scheduler()
    now = datetime.now(timezone.utc)
    scheduler.register_monthly(
        "monthly-test-mix", "compile_monthly_music_mix", {"genre": "sad"},
        start_at=now - timedelta(seconds=1),
    )
    due = scheduler.run_due()
    assert len(due) == 1
    with connect() as conn:
        row = conn.execute(
            "SELECT calendar_monthly,next_run_at FROM schedules WHERE name=?",
            ("monthly-test-mix",),
        ).fetchone()
    assert row["calendar_monthly"] == 1
    next_run = datetime.fromisoformat(row["next_run_at"])
    assert next_run.day == 1
    assert next_run.hour == 3
