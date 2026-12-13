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
    assert asset_metadata["content_rights"]["review-1"]["rights_cleared"] is True
    assert asset_metadata["content_rights"]["review-1"]["license_status"] == "commercial_ok"
    assert job["type"] == "publish_youtube"
    assert job["status"] == "pending"



def test_compilation_cannot_be_approved_before_source_tracks(client, tmp_path):
    with connect() as conn:
        for source_id in ("song-a", "song-b"):
            conn.execute(
                """INSERT INTO content_items
                   (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (source_id, "music_longform", source_id, "ready_to_publish", 60, 0,
                 json.dumps({"human_review_required": True, "copyright_status": "unverified",
                             "third_party_content": True, "third_party_rights_cleared": False}),
                 "now", "now"),
            )
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("mix-review", "music_compilation", "Test compilation", "ready_to_publish", 60, 0,
             json.dumps({"human_review_required": True, "copyright_status": "unverified",
                         "copyright_scan_status": "requires_review", "third_party_content": True,
                         "third_party_rights_cleared": False,
                         "source_content_ids": ["song-a", "song-b"],
                         "video_path": str(tmp_path / "mix.mp4")}),
             "now", "now"),
        )

    payload = {
        "decision": "approve",
        "reviewer": "channel-owner",
        "rights_status": "original",
        "rights_evidence": "Reviewed the compilation and source track rights.",
        "audience_classification": "not_made_for_kids",
    }
    first = client.post("/review/mix-review", json=payload, headers=headers())
    assert first.status_code == 409
    assert "Source track" in first.json()["detail"]

    with connect() as conn:
        for source_id in ("song-a", "song-b"):
            conn.execute(
                "UPDATE content_items SET metadata_json=? WHERE id=?",
                (json.dumps({"human_review_required": False, "human_review": {"decision": "approved"},
                             "copyright_status": "original",
                             "copyright_scan_status": "not_needed_original",
                             "third_party_content": False, "third_party_rights_cleared": True,
                             "policy_status": "pass"}), source_id),
            )

    second = client.post("/review/mix-review", json=payload, headers=headers())
    assert second.status_code == 200
    assert second.json()["decision"] == "approved"



def test_ambiguous_publication_can_be_reconciled_as_uploaded(client):
    with connect() as conn:
        conn.execute(
            """INSERT INTO publications
               (id,content_item_id,platform,status,created_at,metadata_json)
               VALUES(?,?,?,?,?,?)""",
            ("publication-unknown", "review-1", "youtube", "publishing", "now",
             json.dumps({"outcome_unknown": True})),
        )

    pending = client.get("/review/publications/stuck", headers=headers())
    assert pending.status_code == 200
    assert pending.json()["publications"][0]["content_id"] == "review-1"

    response = client.post(
        "/review/publications/review-1/reconcile",
        headers=headers(),
        json={
            "decision": "uploaded",
            "reviewer": "channel-owner",
            "evidence": "Verified this video in YouTube Studio.",
            "video_id": "dQw4w9WgXcQ",
        },
    )
    assert response.status_code == 200
    with connect() as conn:
        publication = conn.execute(
            "SELECT status,external_id FROM publications WHERE id='publication-unknown'"
        ).fetchone()
        item = conn.execute(
            "SELECT status,metadata_json FROM content_items WHERE id='review-1'"
        ).fetchone()
    assert publication["status"] == "published"
    assert publication["external_id"] == "dQw4w9WgXcQ"
    assert item["status"] == "published"
    assert json.loads(item["metadata_json"])["youtube_video_id"] == "dQw4w9WgXcQ"


def test_ambiguous_publication_can_be_retried_only_after_approval(client, tmp_path):
    video_path = tmp_path / "video.mp4"
    video_path.write_bytes(b"rendered-video")
    with connect() as conn:
        item = conn.execute(
            "SELECT metadata_json FROM content_items WHERE id='review-1'"
        ).fetchone()
        metadata = json.loads(item["metadata_json"])
        metadata.update({
            "human_review_required": False,
            "human_review": {"decision": "approved"},
            "copyright_status": "original",
            "copyright_scan_status": "not_needed_original",
            "third_party_content": False,
            "third_party_rights_cleared": True,
            "policy_status": "pass",
            "audience_classification": "not_made_for_kids",
            "video_path": str(video_path),
        })
        conn.execute(
            "UPDATE content_items SET metadata_json=? WHERE id='review-1'",
            (json.dumps(metadata),),
        )
        conn.execute(
            """INSERT INTO publications
               (id,content_item_id,platform,status,created_at,metadata_json)
               VALUES(?,?,?,?,?,?)""",
            ("publication-unknown", "review-1", "youtube", "publishing", "now",
             json.dumps({"outcome_unknown": True})),
        )

    response = client.post(
        "/review/publications/review-1/reconcile",
        headers=headers(),
        json={
            "decision": "not_uploaded",
            "reviewer": "channel-owner",
            "evidence": "Verified no video was created in YouTube Studio.",
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "retry_queued"
    with connect() as conn:
        publication = conn.execute(
            "SELECT status FROM publications WHERE id='publication-unknown'"
        ).fetchone()
        job = conn.execute(
            "SELECT type,status FROM jobs WHERE id=?",
            (response.json()["job_id"],),
        ).fetchone()
    assert publication["status"] == "failed"
    assert job["type"] == "publish_youtube"
    assert job["status"] == "pending"
