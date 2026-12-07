import pytest
from fastapi.testclient import TestClient

import app.database.database as database
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.db")
    monkeypatch.setenv("ACE_API_KEY", "test-key")
    monkeypatch.setenv("MUSIC_ENABLED", "1")
    with TestClient(app) as test_client:
        yield test_client


def auth():
    return {"X-API-Key": "test-key"}


def test_music_api_requires_authentication(client):
    response = client.get("/music/characters")
    assert response.status_code == 401


def test_character_profile_can_be_created_and_listed(client):
    payload = {
        "character": "Test Character",
        "anime": "Test Series",
        "personality": "Quiet, strategic and determined",
        "story": "A fictional character created for the API test",
        "emotional_state": "Resilient",
        "aesthetic": "Dark cinematic atmosphere",
    }
    created = client.post("/music/characters", json=payload, headers=auth())
    assert created.status_code == 201
    assert created.json()["ok"] is True

    listed = client.get("/music/characters", headers=auth())
    assert listed.status_code == 200
    assert listed.json()["characters"][0]["character"] == "Test Character"


def test_music_plan_requires_at_least_one_character(client):
    response = client.post("/music/plan?limit=2", headers=auth())
    assert response.status_code == 409


def test_music_plan_enqueues_job_after_profile_exists(client):
    payload = {
        "character": "Test Character",
        "anime": "Test Series",
        "personality": "Quiet, strategic and determined",
        "story": "A fictional character created for the API test",
    }
    client.post("/music/characters", json=payload, headers=auth())
    response = client.post("/music/plan?limit=2", headers=auth())
    assert response.status_code == 202
    assert response.json()["job_id"]



def test_music_release_and_compilation_lists_are_available(client):
    releases = client.get("/music/releases", headers=auth())
    compilations = client.get("/music/compilations", headers=auth())
    assert releases.status_code == 200
    assert releases.json()["releases"] == []
    assert compilations.status_code == 200
    assert compilations.json()["compilations"] == []



def test_music_generation_is_disabled_without_explicit_enablement(client, monkeypatch):
    monkeypatch.setenv("MUSIC_ENABLED", "0")
    response = client.post("/music/plan?limit=1", headers=auth())
    assert response.status_code == 409
    assert "disabled" in response.json()["detail"]
