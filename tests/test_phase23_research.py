import asyncio
import json
import httpx

from app.database.database import connect
from app.research.source_fetcher import SourceFetcher
from app.research.fact_extractor import FactExtractor
from app.providers.base import ProviderAdapter, ProviderResult
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter


class StaticProvider(ProviderAdapter):
    def __init__(self, output):
        self.output = output
    async def execute(self, capability, payload):
        return ProviderResult(self.output, usage=1)


def test_source_fetcher_extracts_html_and_description():
    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/html"}, text="""
        <html><head><title>Chapter Report</title><meta name='description' content='A useful summary'></head>
        <body><script>ignore()</script><p>Monkey D. Luffy reaches Egghead.</p><p>The chapter ends with a major reveal.</p></body></html>
        """, request=request)
    fetcher = SourceFetcher(transport=httpx.MockTransport(handler))
    result = asyncio.run(fetcher.fetch("https://example.test/chapter"))
    assert result.title == "Chapter Report"
    assert "ignore" not in result.text
    assert "Luffy reaches Egghead" in result.text
    assert result.metadata["description"] == "A useful summary"


def test_source_fetcher_blocks_local_urls():
    fetcher = SourceFetcher(transport=httpx.MockTransport(lambda request: httpx.Response(200, text="bad", request=request)))
    try:
        asyncio.run(fetcher.fetch("http://127.0.0.1/private"))
    except ValueError as exc:
        assert "private/local" in str(exc)
    else:
        raise AssertionError("private URL was not blocked")


def test_source_fetcher_blocks_private_redirects():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"}, request=request)
    fetcher = SourceFetcher(transport=httpx.MockTransport(handler))
    try:
        asyncio.run(fetcher.fetch("https://example.test/redirect"))
    except ValueError as exc:
        assert "private/local" in str(exc)
    else:
        raise AssertionError("private redirect was not blocked")


def test_fact_extractor_rejects_unknown_sources_and_invalid_quotes():
    output = json.dumps([
        {"subject":"Luffy","predicate":"reaches","object":"Egghead","confidence":0.9,"source_ids":["s1"],"quote":"Luffy reaches Egghead"},
        {"subject":"Zoro","predicate":"wins","object":"a duel","confidence":0.9,"source_ids":["ghost"],"quote":"wins"},
        {"subject":"Nami","predicate":"finds","object":"a map","confidence":0.9,"source_ids":["s1"],"quote":"not present"},
    ])
    registry = ProviderRegistry()
    registry.register("llm", "llm", "mock", ["fact_check"], license_status="commercial_ok")
    registry.set_capacity("llm", remaining=5, health="healthy")
    router = ResourceRouter(registry)
    router.attach("llm", StaticProvider(output))
    extractor = FactExtractor(router)
    event = {"id":"e1","series_title":"One Piece","event_type":"chapter","number":1,"metadata_json":"{}"}
    sources = [{"id":"s1","title":"Report","url":"https://example.test","raw_text":"Luffy reaches Egghead.","metadata_json":{}}]
    facts = asyncio.run(extractor.extract(event, sources))
    assert len(facts) == 2
    assert facts[0].source_ids == ["s1"]
    assert facts[0].quote == "Luffy reaches Egghead"
    assert facts[1].quote is None


def test_fact_crosscheck_persists_conflict_and_support():
    extractor = FactExtractor()
    facts = [
        type("F", (), {"subject":"Luffy","predicate":"reaches","object":"Egghead","confidence":0.9,"source_ids":["official"],"quote":None})(),
        type("F", (), {"subject":"Luffy","predicate":"reaches","object":"Elbaf","confidence":0.8,"source_ids":["secondary"],"quote":None})(),
        type("F", (), {"subject":"Luffy","predicate":"reaches","object":"Egghead","confidence":0.9,"source_ids":["official2"],"quote":None})(),
    ]
    ids = extractor.persist(facts)
    assert len(ids) == 3
    with connect() as conn:
        rows = conn.execute("select object,status,supporting_sources_json,conflicting_sources_json from research_claims where subject='Luffy' and predicate='reaches' order by object").fetchall()
    assert len(rows) == 2
    egg = next(r for r in rows if r[0] == "Egghead")
    elbaf = next(r for r in rows if r[0] == "Elbaf")
    assert egg[1] == "supported"
    assert "secondary" in egg[3]
    assert elbaf[1] == "conflicted"
    assert "official" in elbaf[3]


def test_source_fetcher_fails_closed_when_dns_resolution_fails(monkeypatch):
    import socket
    from app.research import source_fetcher

    def unresolved(*args, **kwargs):
        raise socket.gaierror("simulated DNS failure")

    monkeypatch.setattr(source_fetcher.socket, "getaddrinfo", unresolved)
    fetcher = SourceFetcher()
    try:
        asyncio.run(fetcher.fetch("https://unresolved.example.test/source"))
    except ValueError as exc:
        assert "private/local or unresolved" in str(exc)
    else:
        raise AssertionError("unresolved host was not blocked")


def test_source_fetcher_rejects_embedded_url_credentials():
    fetcher = SourceFetcher()
    try:
        asyncio.run(fetcher.fetch("https://user:password@example.test/source"))
    except ValueError as exc:
        assert "embedded credentials" in str(exc)
    else:
        raise AssertionError("credentialed source URL was not blocked")


def test_source_fetcher_blocks_shared_address_space_ip():
    fetcher = SourceFetcher(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="must not fetch", request=request)
        )
    )
    try:
        asyncio.run(fetcher.fetch("http://100.64.0.1/internal"))
    except ValueError as exc:
        assert "private/local" in str(exc)
    else:
        raise AssertionError("shared address space IP was not blocked")
