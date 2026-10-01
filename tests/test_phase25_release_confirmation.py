from datetime import datetime, timezone
import pytest
from app.database.database import initialize
from app.research.models import ReleaseEvent
from app.research.release_store import ReleaseStore
from app.research.adapters.manga_plus import MangaPlusTitleAdapter
@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
 monkeypatch.setenv('DATABASE_URL',f'sqlite:///{tmp_path}/test.db'); initialize()
def ev(provider,n,required=2):
 return ReleaseEvent('src',f'op:{provider}:{n}','manga','one-piece','One Piece','chapter',n,f'One Piece Chapter {n}','https://example.test',datetime.now(timezone.utc),{'source_role':'official_release_catalog','provider':provider,'required_official_sources':required})
def test_two_sources_confirm_same_release():
 s=ReleaseStore(); new,eid=s.insert(ev('viz',1194)); assert new; assert s.verification(eid)['status']=='pending_confirmation'; new,eid2=s.insert(ev('manga_plus',1194)); assert not new and eid2==eid; assert s.verification(eid)['status']=='confirmed'
def test_disagreement_keeps_both_pending():
 s=ReleaseStore(); _,a=s.insert(ev('viz',1195)); _,b=s.insert(ev('manga_plus',1194)); assert a!=b; assert s.verification(a)['status']=='pending_confirmation'; assert s.verification(b)['status']=='pending_confirmation'
def test_single_source_policy():
 s=ReleaseStore(); _,eid=s.insert(ev('viz',1194,1)); assert s.is_publishable_release(eid)
def test_mp_current_format():
 t='#1193 · Sep 13, 2026 Chapter 1193: Still Practicing #1194 · Sep 27, 2026 Chapter 1194: All Things Are In Flux'; assert MangaPlusTitleAdapter._parse_latest(t)[0]==1194
