import re,json
import httpx
from html.parser import HTMLParser
from app.research.base import SourceAdapter
from app.research.models import ReleaseEvent
from app.database.database import connect
class _TextParser(HTMLParser):
    def __init__(self): super().__init__(); self.parts=[]
    def handle_data(self,data):
        if data.strip(): self.parts.append(data.strip())
class OfficialReleasePageAdapter(SourceAdapter):
    def __init__(self,name,url,medium,series_id,series_title,event_type=None,number_pattern=None,emit_initial=False):
        self.name=name; self.url=url; self.medium=medium; self.series_id=series_id; self.series_title=series_title
        self.event_type=event_type or ('episode' if medium=='anime' else 'chapter'); self.emit_initial=emit_initial
        self.number_pattern=number_pattern or r'(?i)(?:chapter|ch\.?|episode|ep\.?)\s*#?\s*(\d+(?:\.\d+)?)'
        self.state_key=f'official:{name}'
    def _last(self):
        with connect() as c:
            r=c.execute('SELECT state_json FROM monitor_state WHERE adapter_id=?',(self.state_key,)).fetchone()
        return json.loads(r['state_json']).get('last_number') if r else None
    def _save(self,n):
        with connect() as c:
            c.execute('INSERT INTO monitor_state(adapter_id,state_json,updated_at) VALUES(?,?,datetime(\'now\')) ON CONFLICT(adapter_id) DO UPDATE SET state_json=excluded.state_json,updated_at=excluded.updated_at',(self.state_key,json.dumps({'last_number':n}),))
    async def poll(self):
        async with httpx.AsyncClient(timeout=30,headers={'User-Agent':'AnimeContentEngine/1.0'}) as c:
            r=await c.get(self.url); r.raise_for_status()
        p=_TextParser(); p.feed(r.text); text=' '.join(p.parts)
        nums=[float(m.group(1)) for m in re.finditer(self.number_pattern,text)]
        if not nums:return []
        number=max(nums); number=int(number) if number.is_integer() else number
        last=self._last()
        self._save(number)
        if self.emit_initial:
            return [self._event(number)]
        if last is None:
            return []
        if number<=last:return []
        return [self._event(number)]
    def _event(self,number):
        return ReleaseEvent(self.name,f'{self.series_id}:{self.event_type}:{number}',self.medium,self.series_id,self.series_title,self.event_type,number,f'{self.series_title} {self.event_type.title()} {number}',self.url,None,{'monitor_only':True,'official_page':self.url})
