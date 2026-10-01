import pytest
from app.database import database
from app.database.database import initialize


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    """Give every test a fresh initialized SQLite database."""
    db = tmp_path / "engine-test.sqlite"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    initialize(db)
    monkeypatch.setenv("REQUIRE_SCRIPT_EVIDENCE", "0")
    return db
