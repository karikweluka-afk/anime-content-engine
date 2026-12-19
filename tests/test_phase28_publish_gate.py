import json
from pathlib import Path
import pytest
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
    setup(tmp_path); insert_content('c1', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','audience_classification':'not_made_for_kids','audience_classification_status':'pass','safety_scan_status':'pass','ai_generated_media':False,'ai_disclosure_required':False,'human_review_required':False})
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


def test_publish_gate_rejects_unregistered_video_path_even_when_other_assets_are_cleared(tmp_path):
    setup(tmp_path)
    insert_content("c8", metadata={
        "copyright_status":"original","copyright_scan_status":"not_needed_original",
        "third_party_content":False,"policy_status":"pass",
        "audience_classification":"not_made_for_kids","ai_disclosure_required":False,
    })
    expected = tmp_path / "expected.mp4"
    unrelated = tmp_path / "unrelated.mp4"
    expected.write_bytes(b"video")
    unrelated.write_bytes(b"video")
    with database.connect() as c:
        c.execute(
            "INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) VALUES(?,?,?,?,?,datetime('now'))",
            ("a8","video",str(unrelated),"commercial_ok",json.dumps({"content_id":"c8","rights_cleared":True})),
        )
    result = PublishGate().check("c8", expected)
    assert not result["ok"]
    assert any("does not match a registered" in error for error in result["errors"])

def test_duplicate_asset_rights_are_scoped_to_each_content_use(tmp_path):
    from app.production.assets import AssetStore

    setup(tmp_path)
    safe_meta = {
        "copyright_status": "original",
        "copyright_scan_status": "not_needed_original",
        "third_party_content": False,
        "policy_status": "pass",
        "audience_classification": "not_made_for_kids",
        "audience_classification_status": "pass",
        "safety_scan_status": "pass",
        "ai_generated_media": False,
        "ai_disclosure_required": False,
        "human_review_required": False,
    }
    insert_content("rights-safe", metadata=safe_meta)
    insert_content("rights-review", metadata=safe_meta)
    video = tmp_path / "shared.mp4"
    video.write_bytes(b"identical video bytes")
    store = AssetStore()
    store.register("video", video, license_status="commercial_ok",
                   metadata={"content_id": "rights-safe", "rights_cleared": True,
                             "rights_basis": "verified-original"})
    store.register("video", video, license_status="commercial_ok",
                   metadata={"content_id": "rights-review", "rights_cleared": True,
                             "rights_basis": "provider-review-required",
                             "third_party_content": True,
                             "third_party_rights_cleared": False})

    assert PublishGate().check("rights-safe", video)["ok"] is True
    blocked = PublishGate().check("rights-review", video)
    assert blocked["ok"] is False
    assert any("commercially cleared for this content use" in error for error in blocked["errors"])

def test_manual_review_api_is_not_exposed_and_missing_evidence_stays_blocked(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    setup(tmp_path)
    monkeypatch.setenv("ACE_API_KEY", "review-secret")
    video = tmp_path / "review-blocked.mp4"
    video.write_bytes(b"rendered video")
    insert_content("review-blocked", metadata={
        "copyright_status": "original",
        "copyright_scan_status": "not_needed_original",
        "third_party_content": False,
        "policy_status": "requires_review",
        "audience_classification": "not_made_for_kids",
        "audience_classification_status": "pass",
        "safety_scan_status": "pass",
        "ai_generated_media": False,
        "ai_disclosure_required": False,
        "human_review_required": False,
    })
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) "
            "VALUES(?,?,?,?,?,datetime('now'))",
            ("review-blocked-video", "video", str(video), "commercial_ok",
             json.dumps({"content_id": "review-blocked", "rights_cleared": True})),
        )
    with TestClient(app) as client:
        assert client.get("/review/pending").status_code == 404
        assert client.post("/review/review-blocked", json={
            "decision": "approve", "reviewer": "operator",
        }).status_code == 404
    result = PublishGate().check("review-blocked", video)
    assert result["ok"] is False
    assert any("platform policy scan" in error for error in result["errors"])


def test_automated_evidence_producer_admits_original_local_animation(tmp_path, monkeypatch):
    setup(tmp_path)
    monkeypatch.setenv("YOUTUBE_AUDIENCE_CLASSIFICATION", "not_made_for_kids")
    video = tmp_path / "original-animation.mp4"
    video.write_bytes(b"verified-rendered-video")
    insert_content("original-animation", kind="animated_comedy_short", metadata={
        "original_work": True,
        "third_party_content": False,
        "copyright_status": "pending",
        "copyright_scan_status": "pending",
        "policy_status": "pending",
        "audience_classification": "unknown",
        "audience_classification_status": "pending",
        "safety_scan_status": "pending",
        "ai_generated_media": True,
        "ai_disclosure_required": True,
        "ai_disclosure_status": "pending",
        "contains_synthetic_media": True,
        "human_review_required": False,
        "narration": "The masked knight enters the ruined cathedral as the siege begins.",
    })
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) "
            "VALUES(?,?,?,?,?,datetime('now'))",
            ("original-animation-video", "video", str(video), "commercial_ok",
             json.dumps({"content_id": "original-animation", "rights_cleared": True,
                         "third_party_content": False})),
        )
    result = PublishGate().check("original-animation", video)
    assert result["ok"] is True
    with database.connect() as conn:
        meta = json.loads(conn.execute(
            "SELECT metadata_json FROM content_items WHERE id='original-animation'"
        ).fetchone()["metadata_json"])
    assert meta["copyright_status"] == "original"
    assert meta["copyright_scan_status"] == "not_needed_original"
    assert meta["policy_status"] == "pass"
    assert meta["safety_scan_status"] == "pass"
    assert meta["audience_classification"] == "not_made_for_kids"
    assert meta["ai_disclosed"] is True
    assert meta["ai_disclosure_status"] == "pass"


@pytest.mark.asyncio
async def test_automatic_recheck_enqueues_publication_when_evidence_passes(tmp_path, monkeypatch):
    from app.queue.queue import JobQueue
    from app.workflow.handlers import Workflow

    setup(tmp_path)
    video = tmp_path / "recheck-ready.mp4"
    video.write_bytes(b"verified video")
    insert_content("recheck-ready", metadata={"human_review_required": False})
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) "
            "VALUES(?,?,?,?,?,datetime('now'))",
            ("recheck-video", "video", str(video), "commercial_ok",
             json.dumps({"content_id": "recheck-ready", "rights_cleared": True})),
        )

    class PassingGate:
        def check(self, content_id, path):
            assert content_id == "recheck-ready"
            assert Path(path).is_file()
            return {"ok": True, "errors": []}

    workflow = Workflow.__new__(Workflow)
    workflow.publisher = object()
    workflow.publish_gate = PassingGate()
    queued = {}
    monkeypatch.setattr(
        JobQueue, "enqueue",
        lambda self, *args, **kwargs: (queued.update(kwargs) or "publication-recheck-job"),
    )
    result = await workflow.recheck_held_publications({"payload": {}})
    assert result["queued"] == [{
        "content_id": "recheck-ready", "job_id": "publication-recheck-job",
    }]
    assert queued["compute_class"] == "light"
    assert queued["idempotency_key"] == "publish-youtube:recheck-ready:attempt:1"
