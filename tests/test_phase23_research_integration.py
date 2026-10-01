import asyncio
import httpx

from app.database.database import connect
from app.providers.base import ProviderAdapter, ProviderResult
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.research.researcher import ResearchEngine
from app.research.source_fetcher import SourceFetcher


class SearchAndFactProvider(ProviderAdapter):
    def __init__(self):
        self.calls = []
    async def execute(self, capability, payload):
        self.calls.append(capability)
        if capability == "web_search":
            return ProviderResult([{"title":"Official chapter report","url":"https://official.test/ch1","description":"The chapter confirms the reveal."}], usage=1)
        return ProviderResult('[{"subject":"Luffy","predicate":"discovers","object":"the hidden truth","confidence":0.95,"source_ids":["PLACEHOLDER"],"quote":"The chapter confirms the reveal."}]', usage=1)


def test_research_fetches_pages_and_persists_grounded_facts():
    provider = SearchAndFactProvider()
    registry = ProviderRegistry()
    registry.register("search", "search", "mock", ["web_search"], license_status="commercial_ok")
    registry.register("facts", "llm", "mock", ["fact_check"], license_status="commercial_ok")
    registry.set_capacity("search", remaining=5, health="healthy")
    registry.set_capacity("facts", remaining=5, health="healthy")
    router = ResourceRouter(registry)
    router.attach("search", provider)
    router.attach("facts", provider)

    def handler(request):
        return httpx.Response(200, headers={"content-type":"text/html"}, text="<html><title>Official chapter report</title><p>The chapter confirms the reveal.</p></html>", request=request)
    fetcher = SourceFetcher(transport=httpx.MockTransport(handler))

    # The fact provider needs the source ID, which is generated from fetched text.
    # Use a small wrapper that rewrites the placeholder after the source is known.
    class DynamicFactProvider(SearchAndFactProvider):
        async def execute(self, capability, payload):
            if capability == "web_search":
                return await super().execute(capability, payload)
            source_id = payload["prompt"].split('"id": "')[1].split('"')[0]
            self.calls.append(capability)
            return ProviderResult('[{"subject":"Luffy","predicate":"discovers","object":"the hidden truth","confidence":0.95,"source_ids":["'+source_id+'"],"quote":"The chapter confirms the reveal."}]', usage=1)

    provider2 = DynamicFactProvider()
    router.attach("search", provider2)
    router.attach("facts", provider2)
    with connect() as conn:
        conn.execute("insert into release_events(id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at) values(?,?,?,?,?,?,?,?,?,datetime('now'))", ('ev23','m:s:chapter:1','manga','s','One Piece','chapter',1,'Chapter 1','{}'))

    result = asyncio.run(ResearchEngine(router, fetcher=fetcher).research("ev23"))
    assert len(result["source_ids"]) == 1
    assert len(result["fact_ids"]) == 1
    with connect() as conn:
        source = conn.execute("select raw_text,source_type from sources where id=?", (result["source_ids"][0],)).fetchone()
        fact = conn.execute("select subject,predicate,object from facts where id=?", (result["fact_ids"][0],)).fetchone()
    assert "confirms the reveal" in source[0]
    assert source[1] == "web_page"
    assert tuple(fact) == ("Luffy", "discovers", "the hidden truth")
