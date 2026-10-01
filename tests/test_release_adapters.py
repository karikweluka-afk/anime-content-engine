import asyncio
from app.research.adapters.official_page import OfficialReleasePageAdapter
from app.research.adapters.rss import RSSReleaseAdapter

class Resp:
    def __init__(self,text): self.text=text
    def raise_for_status(self): pass

class Client:
    def __init__(self,*a,**kw): pass
    async def __aenter__(self): return self
    async def __aexit__(self,*a): pass
    async def get(self,url): return Resp('<html><body>Latest: Chapter 1194 September 27</body></html>')

def test_official_page(monkeypatch):
    import app.research.adapters.official_page as m
    monkeypatch.setattr(m.httpx,'AsyncClient',Client)
    a=OfficialReleasePageAdapter('viz-test','https://example','manga','one-piece','One Piece',emit_initial=True)
    e=asyncio.run(a.poll())
    assert e[0].number==1194

class RSSClient(Client):
    async def get(self,url):
        return Resp('<rss><channel><item><title>One Piece Chapter 1194</title><link>https://x/1194</link><guid>x1194</guid></item></channel></rss>')

def test_rss(monkeypatch):
    import app.research.adapters.rss as m
    monkeypatch.setattr(m.httpx,'AsyncClient',RSSClient)
    e=asyncio.run(m.RSSReleaseAdapter('rss','https://x','manga','op','One Piece').poll())
    assert e[0].number==1194
