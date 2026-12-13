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
    setup(tmp_path); insert_content('c1', metadata={'copyright_status':'original','copyright_scan_status':'not_needed_original','third_party_content':False,'policy_status':'pass','audience_classification':'not_made_for_kids','ai_disclosure_required':False,'human_review_required':False,'human_review':{'decision':'approved'}})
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
        "ai_disclosure_required": False,
        "human_review_required": False,
        "human_review": {"decision": "approved"},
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

def test_human_review_clears_only_the_reviewed_content_asset_use(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    setup(tmp_path)
    monkeypatch.setenv("ACE_API_KEY", "review-secret")
    video = tmp_path / "reviewed.mp4"
    video.write_bytes(b"rendered video")
    insert_content("reviewed-item", status="ready_to_publish", kind="animated_comedy_short",
                   metadata={"human_review_required": True, "copyright_status": "unverified",
                             "copyright_scan_status": "requires_review", "third_party_content": True,
                             "third_party_rights_cleared": False, "policy_status": "requires_review",
                             "audience_classification": "not_made_for_kids", "ai_disclosure_required": False})
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO production_manifests(content_id,manifest_json,updated_at) VALUES(?,?,datetime('now'))",
            ("reviewed-item", json.dumps({"video_path": str(video)})),
        )
        conn.execute(
            "INSERT INTO assets(id,asset_type,uri,license_status,metadata_json,created_at) VALUES(?,?,?,?,?,datetime('now'))",
            ("shared-review-asset", "video", str(video), "requires_review", json.dumps({
                "content_id": "reviewed-item",
                "content_ids": ["reviewed-item", "other-content"],
                "rights_cleared": False,
                "third_party_content": True,
                "third_party_rights_cleared": False,
                "content_rights": {
                    "reviewed-item": {"license_status": "requires_review", "rights_cleared": False,
                                      "third_party_content": True, "third_party_rights_cleared": False},
                    "other-content": {"license_status": "requires_review", "rights_cleared": False,
                                      "third_party_content": True, "third_party_rights_cleared": False},
                },
            })),
        )

    with TestClient(app) as client:
        response = client.post("/review/reviewed-item", headers={"X-API-Key": "review-secret"}, json={
            "decision": "approve", "reviewer": "operator",
            "notes": "Rights evidence reviewed and retained.",
            "rights_status": "cleared",
            "rights_evidence": "Verified licence and permission evidence retained in project records.",
            "audience_classification": "not_made_for_kids",
            "privacy_status": "private",
            "ai_disclosure_required": False,
            "ai_disclosed": False,
        })
    assert response.status_code == 200

    with database.connect() as conn:
        row = conn.execute("SELECT metadata_json FROM assets WHERE id='shared-review-asset'").fetchone()
    rights = json.loads(row["metadata_json"])["content_rights"]
    assert rights["reviewed-item"]["license_status"] == "commercial_ok"
    assert rights["reviewed-item"]["rights_cleared"] is True
    assert rights["other-content"]["rights_cleared"] is False
    assert PublishGate().check("reviewed-item", video)["ok"] is True

def test_human_review_cannot_waive_pipeline_required_ai_disclosure(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    setup(tmp_path)
    monkeypatch.setenv("ACE_API_KEY", "review-secret")
    insert_content("ai-disclosure-item", status="ready_to_publish", kind="animated_comedy_short",
                   metadata={"human_review_required": True, "ai_disclosure_required": True})
    with TestClient(app) as client:
        response = client.post("/review/ai-disclosure-item",
            headers={"X-API-Key": "review-secret"}, json={
                "decision": "approve", "reviewer": "operator",
                "rights_status": "original",
                "rights_evidence": "Original work confirmed with retained source files.",
                "audience_classification": "not_made_for_kids",
                "privacy_status": "private",
                "ai_disclosure_required": False,
                "ai_disclosed": False,
            })
    assert response.status_code == 422
    assert "disclosure" in response.json()["detail"].lower()
