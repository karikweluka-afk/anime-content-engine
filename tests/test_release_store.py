from datetime import datetime, timezone
from app.database.database import initialize
from app.research.release_store import ReleaseStore
from app.research.models import ReleaseEvent

def test_multiple_sources_one_event(tmp_path,monkeypatch):
    import app.database.database as d
    db=tmp_path/'db.sqlite'; monkeypatch.setattr(d,'DEFAULT_DB',db); initialize(db)
    e1=ReleaseEvent('viz','1','manga','op','One Piece','chapter',1194,'Chapter 1194','https://viz',datetime.now(timezone.utc))
    e2=ReleaseEvent('mangaplus','2','manga','op','One Piece','chapter',1194,'Chapter 1194','https://mp',datetime.now(timezone.utc))
    s=ReleaseStore(); a=s.insert(e1); b=s.insert(e2)
    assert a[0] is True and b[0] is False
    with d.connect(db) as c:
        assert c.execute('select count(*) n from release_events').fetchone()['n']==1
        assert c.execute('select count(*) n from release_event_sources').fetchone()['n']==2
