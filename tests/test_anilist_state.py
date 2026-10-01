import asyncio
import json
from app.database.database import initialize
from app.research.adapters.anilist import AniListAdapter

class Resp:
    def __init__(self,n): self.n=n
    def raise_for_status(self): pass
    def json(self): return {'data':{'Media':{'id':1,'title':{'english':'Test'},'type':'ANIME','episodes':self.n,'chapters':None,'status':'RELEASING','nextAiringEpisode':None}}}

class Client:
    n=1
    def __init__(self,*a,**kw): pass
    async def __aenter__(self): return self
    async def __aexit__(self,*a): pass
    async def post(self,*a,**kw): return Resp(self.n)

def test_anilist_state_survives_new_adapter(tmp_path,monkeypatch):
    import app.database.database as d
    db=tmp_path/'db.sqlite'; monkeypatch.setattr(d,'DEFAULT_DB',db); initialize(db)
    import app.research.adapters.anilist as m
    monkeypatch.setattr(m.httpx,'AsyncClient',Client)
    a=AniListAdapter(1,'anime',series_title='Test')
    assert asyncio.run(a.poll())==[]
    Client.n=2
    b=AniListAdapter(1,'anime',series_title='Test')
    events=asyncio.run(b.poll())
    assert [e.number for e in events]==[2]
