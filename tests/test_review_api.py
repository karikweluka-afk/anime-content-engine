import json

import pytest
from fastapi.testclient import TestClient

import app.database.database as database
from app.database.database import connect
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "engine.db"
    monkeypatch.setattr(database, "DEFAULT_DB", path)
    monkeypatch.setenv("ACE_API_KEY", "test-key")
    with TestClient(app) as test_client:
        with connect(path) as conn:
            conn.execute(
                """INSERT INTO content_items
                   (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    "review-1", "short", "Test anime summary", "ready_to_publish",
                    50, 0,
                    json.dumps({
                        "narration": "Original commentary about a fictional chapter.",
                        "human_review_required": True,
                        "copyright_status": "unverified",
                        "copyright_scan_status": "requires_review",
                        "third_party_content": True,
                        "third_party_rights_cleared": False,
                    }),
                    "now", "now",
                ),
            )
            conn.execute(
                "INSERT INTO production_manifests(content_id,manifest_json,updated_at) VALUES(?,?,?)",
                ("review-1", json.dumps({"video_path": str(tmp_path / "video.mp4")}), "now"),
            )
            conn.execute(
                """INSERT INTO assets
                   (id,asset_type,uri,license_status,metadata_json,created_at)
                   VALUES(?,?,?,?,?,?)""",
                ("asset-1", "image", "image.png", "commercial_ok",
                 json.dumps({"content_id": "review-1", "rights_cleared": False,
                             "third_party_content": True, "third_party_rights_cleared": False}),
                 "now"),
            )
        yield test_client


def headers():
    return {"X-API-Key": "test-key"}


def test_pending_review_lists_content_and_video_path(client, tmp_path):
    response = client.get("/review/pending", headers=headers())
    assert response.status_code == 200
    assert response.json()["pending"][0]["content_id"] == "review-1"
    assert response.json()["pending"][0]["video_path"] == str(tmp_path / "video.mp4")


def test_approval_requires_explicit_audience_classification(client):
    response = client.post(
        "/review/review-1",
        headers=headers(),
        json={
            "decision": "approve",
            "reviewer": "channel-owner",
            "rights_status": "original",
            "rights_evidence": "Reviewed narration and confirmed original commentary.",
        },
    )
    assert response.status_code == 422


def test_approval_records_rights_review_and_queues_publication(client):
    response = client.post(
        "/review/review-1",
        headers=headers(),
        json={
            "decision": "approve",
            "reviewer": "channel-owner",
            "rights_status": "original",
            "rights_evidence": "Reviewed narration and confirmed original commentary.",
            "audience_classification": "not_made_for_kids",
        },
    )
    assert response.status_code == 200
    assert response.json()["publication_job_id"]

    with connect() as conn:
        item = conn.execute(
            "SELECT metadata_json FROM content_items WHERE id='review-1'"
        ).fetchone()
        asset = conn.execute(
            "SELECT metadata_json FROM assets WHERE id='asset-1'"
        ).fetchone()
        job = conn.execute(
            "SELECT type,status FROM jobs WHERE id=?",
            (response.json()["publication_job_id"],),
        ).fetchone()

    metadata = json.loads(item["metadata_json"])
    asset_metadata = json.loads(asset["metadata_json"])
    assert metadata["human_review_required"] is False
    assert metadata["copyright_status"] == "original"
    assert asset_metadata["rights_cleared"] is True
    assert job["type"] == "publish_youtube"
    assert job["status"] == "pending"
