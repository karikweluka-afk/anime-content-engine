import json
from app.database.database import connect

class ResearchPackageBuilder:
    def build_for_event(self,release_event_id):
        with connect() as conn:
            event=conn.execute('select * from release_events where id=?',(release_event_id,)).fetchone()
            if not event: raise KeyError(release_event_id)
            sources=conn.execute('''select s.* from sources s
                join release_event_sources res on res.source_id=s.id
                where res.release_event_id=?''',(release_event_id,)).fetchall()
            source_ids=[s['id'] for s in sources]
            facts=[]
            if source_ids:
                marks=','.join('?' for _ in source_ids)
                facts=conn.execute(f'''select * from facts where source_id in ({marks}) order by confidence desc''',source_ids).fetchall()
        meta=json.loads(event['metadata_json'] or '{}')
        return {'event':{'id':event['id'],'source':event['medium'],'title':event['title'] or event['series_title'],
            'published_at':event['published_at'],'metadata':meta,
            'sources':[{'id':s['id'],'type':s['source_type'],'url':s['url'],'title':s['title'],'raw_text':s['raw_text'] or ''} for s in sources]},
            'facts':[{'id':f['id'],'source_id':f['source_id'],'subject':f['subject'],'predicate':f['predicate'],'object':f['object'],'confidence':f['confidence'],'evidence':json.loads(f['evidence_json'])} for f in facts],
            'rules':{'do_not_invent_missing_facts':True,'preserve_spoiler_level':meta.get('spoiler_level',1),'cite_internal_evidence':True}}
