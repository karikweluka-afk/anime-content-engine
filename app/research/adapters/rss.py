import re
from datetime import timezone
from xml.etree import ElementTree as ET
import httpx
from app.research.base import SourceAdapter
from app.research.models import ReleaseEvent
class RSSReleaseAdapter(SourceAdapter):
    def __init__(self,name,url,medium,series_id,series_title,event_type=None,headers=None):
        self.name=name; self.url=url; self.medium=medium; self.series_id=series_id; self.series_title=series_title; self.event_type=event_type or ('episode' if medium=='anime' else 'chapter'); self.headers=headers or {}
    async def poll(self):
        async with httpx.AsyncClient(timeout=30,headers=self.headers) as c:
            r=await c.get(self.url); r.raise_for_status()
        root=ET.fromstring(r.text); events=[]
        for item in root.iter():
            if item.tag.rsplit('}',1)[-1] != 'item': continue
            fields={}
            for child in item:
                fields[child.tag.rsplit('}',1)[-1]]= (child.text or '').strip()
            title=fields.get('title',''); link=fields.get('link') or None; guid=fields.get('guid') or link or title; pub=fields.get('pubDate','')
            number=self._number(title)
            events.append(ReleaseEvent(self.name,guid,self.medium,self.series_id,self.series_title,self.event_type,number,title,link,self._date(pub)))
        return events
    @staticmethod
    def _number(title):
        m=re.search(r'(?i)(?:episode|ep\.?|chapter|ch\.?)\s*#?\s*(\d+(?:\.\d+)?)',title)
        if not m:return None
        n=float(m.group(1)); return int(n) if n.is_integer() else n
    @staticmethod
    def _date(value):
        if not value:return None
        from email.utils import parsedate_to_datetime
        try:return parsedate_to_datetime(value).astimezone(timezone.utc)
        except Exception:return None
