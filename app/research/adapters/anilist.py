import httpx
from datetime import datetime, timezone
from app.research.base import SourceAdapter
from app.research.models import ReleaseEvent
from app.database.database import connect
import json

QUERY='''query ($id:Int!) { Media(id:$id) { id title { romaji english native } type episodes chapters status nextAiringEpisode { episode airingAt } } }'''

class AniListAdapter(SourceAdapter):
    """Metadata monitor. It watches configured AniList media IDs and emits a new
    episode/chapter when the observed count increases."""
    name='anilist'
    def __init__(self, media_id, medium, series_id=None, series_title=None, endpoint='https://graphql.anilist.co', max_catchup=10):
        self.media_id=media_id; self.medium=medium; self.max_catchup=max(1,int(max_catchup)); self.series_id=series_id or str(media_id)
        self.series_title=series_title or self.series_id; self.endpoint=endpoint
        self._last=None
        self.state_key=f'anilist:{self.media_id}:{self.medium}'
    def _load_last(self):
        with connect() as conn:
            row=conn.execute('SELECT state_json FROM monitor_state WHERE adapter_id=?',(self.state_key,)).fetchone()
        if not row: return None
        return json.loads(row['state_json']).get('last_count')
    def _save_last(self,count):
        with connect() as conn:
            conn.execute('''INSERT INTO monitor_state(adapter_id,state_json,updated_at) VALUES(?,?,datetime('now'))
                ON CONFLICT(adapter_id) DO UPDATE SET state_json=excluded.state_json,updated_at=excluded.updated_at''',
                (self.state_key,json.dumps({'last_count':count})))
    async def poll(self):
        async with httpx.AsyncClient(timeout=30) as c:
            r=await c.post(self.endpoint,json={'query':QUERY,'variables':{'id':self.media_id}}); r.raise_for_status()
        data=r.json()['data']['Media']
        count=data.get('episodes') if self.medium=='anime' else data.get('chapters')
        last=self._load_last() if self._last is None else self._last
        if count is None or last is None:
            self._last=count
            self._save_last(count)
            return []
        if count <= last:
            return []
        events=[]
        for n in range(last+1,min(count,last+self.max_catchup)+1):
            events.append(ReleaseEvent('anilist',f'{self.media_id}:{n}',self.medium,self.series_id,
                self.series_title,'episode' if self.medium=='anime' else 'chapter',n,
                f'{self.series_title} {n}',f'https://anilist.co/{data["type"].lower()}/{self.media_id}',
                datetime.now(timezone.utc),{'anilist_media_id':self.media_id}))
        emitted=min(count,last+self.max_catchup)
        self._last=emitted
        self._save_last(emitted)
        return events
