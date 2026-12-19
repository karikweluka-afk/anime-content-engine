from fastapi.testclient import TestClient

from app.main import app


def test_manual_review_and_reconciliation_routes_are_not_exposed():
    with TestClient(app) as client:
        assert client.get("/review/pending").status_code == 404
        assert client.post("/review/example", json={
            "decision": "approve", "reviewer": "operator",
        }).status_code == 404
        assert client.get("/review/publications/stuck").status_code == 404
        assert client.post("/review/publications/example/reconcile", json={
            "decision": "uploaded", "reviewer": "operator",
            "evidence": "Manual reconciliation is not an automated release gate.",
            "video_id": "abcdefghijk",
        }).status_code == 404
