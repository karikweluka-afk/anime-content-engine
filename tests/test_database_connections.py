import sqlite3

from app.database import database


def test_connect_resolves_path_and_creates_parent(tmp_path):
    path = tmp_path / "nested" / "state" / "engine.db"

    with database.connect(path) as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        conn.execute("CREATE TABLE probe (value TEXT)")
        conn.execute("INSERT INTO probe VALUES ('ok')")

    assert path.is_file()


def test_connect_retries_transient_open_errors(tmp_path, monkeypatch):
    path = tmp_path / "engine.db"
    real_connect = sqlite3.connect
    calls = {"count": 0}

    def flaky_connect(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] < 3:
            raise sqlite3.OperationalError("unable to open database file")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(database.sqlite3, "connect", flaky_connect)
    with database.connect(path, retries=3) as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1

    assert calls["count"] == 3


def test_connect_does_not_retry_non_transient_errors(tmp_path, monkeypatch):
    def broken_connect(*args, **kwargs):
        raise sqlite3.OperationalError("malformed database schema")

    monkeypatch.setattr(database.sqlite3, "connect", broken_connect)
    try:
        database.connect(tmp_path / "engine.db", retries=5)
    except sqlite3.OperationalError as exc:
        assert "malformed database schema" in str(exc)
    else:
        raise AssertionError("Expected the non-transient SQLite error")
