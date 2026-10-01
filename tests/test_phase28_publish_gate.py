import json
from pathlib import Path
from app.database import database
from app.publishing.gate import PublishGate
from app.youtube.publisher import PublicationStore, PublishResult


def setup(tmp_path):
    database.DEFAULT_DB = tmp_path/'db.sqlite'
    database.initialize()


def insert_content(content_id, status='ready_to_publish', kind='music_longform', metadata=None):
    with database.connect() as c:
        c.execute("INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,datetime('now'),datetime('now'))",
                  (content_id, kind, 'Title', status, 50, 0, json.dumps(metadata or {})))


def test_publish_gate_accepts_ready_commercial_content(tmp_path):
    setup(tmp_path); insert_content('c1', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','audience_classification':'not_made_for_kids','ai_disclosure_required':False})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    with database.connect() as c:
        c.execute("INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                  ('a1','video',str(video),'commercial_ok',json.dumps({'content_id':'c1','rights_cleared':True})))
    result=PublishGate().check('c1', video)
    assert result['ok'] is True


def test_publish_gate_blocks_unknown_license(tmp_path):
    setup(tmp_path); insert_content('c2', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','audience_classification':'not_made_for_kids','ai_disclosure_required':False})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    with database.connect() as c:
        c.execute("INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) VALUES(?,?,?,?,?,datetime('now'))",
                  ('a2','music',str(tmp_path/'song.mp3'),'unknown',json.dumps({'content_id':'c2','rights_cleared':True})))
    result=PublishGate().check('c2', video)
    assert not result['ok']
    assert any('commercially cleared' in e for e in result['errors'])


def test_publication_failed_claim_can_be_reclaimed(tmp_path):
    setup(tmp_path); insert_content('c3')
    store=PublicationStore(); first=store.claim('c3'); store.fail(first['id'],'temporary failure')
    second=store.claim('c3')
    assert second['id']==first['id']
    assert second['status']=='publishing'


def test_publish_gate_blocks_unlicensed_third_party_content(tmp_path):
    setup(tmp_path); insert_content('c4', metadata={'copyright_status':'cleared','copyright_scan_status':'cleared','third_party_content':True,'third_party_rights_cleared':False,'policy_status':'pass','audience_classification':'not_made_for_kids','ai_disclosure_required':False})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    with database.connect() as c:
        c.execute("INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) VALUES(?,?,?,?,?,datetime('now'))", ('a4','video',str(video),'commercial_ok',json.dumps({'content_id':'c4','rights_cleared':False,'third_party_content':True}),))
    result=PublishGate().check('c4', video)
    assert not result['ok']
    assert any('third-party' in e for e in result['errors'])


def test_publish_gate_blocks_missing_ai_disclosure(tmp_path):
    setup(tmp_path); insert_content('c5', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','ai_disclosure_required':True,'ai_disclosed':False})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    result=PublishGate().check('c5', video)
    assert not result['ok']
    assert any('disclosure' in e for e in result['errors'])


def test_publish_gate_blocks_unverified_policy_status(tmp_path):
    setup(tmp_path); insert_content('c6', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'review','ai_disclosure_required':False})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    result=PublishGate().check('c6', video)
    assert not result['ok']
    assert any('policy' in e.lower() for e in result['errors'])


def test_publish_gate_blocks_obvious_high_risk_text(tmp_path):
    setup(tmp_path); insert_content('c7', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','audience_classification':'not_made_for_kids','ai_disclosure_required':False,'narration':'This is a guaranteed profit scheme. Send crypto to claim your free giveaway.'})
    video=tmp_path/'video.mp4'; video.write_bytes(b'video')
    result=PublishGate().check('c7', video)
    assert not result['ok']
    assert any('policy scanner' in e for e in result['errors'])
