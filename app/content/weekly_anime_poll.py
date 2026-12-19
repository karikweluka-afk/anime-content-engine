"""Deterministic weekly anime poll selection with immutable weekly winners."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from app.database.database import connect


def initialize_poll_tables() -> None:
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS anime_weekly_polls (
            id TEXT PRIMARY KEY, week_key TEXT NOT NULL UNIQUE,
            options_json TEXT NOT NULL, status TEXT NOT NULL,
            opens_at TEXT NOT NULL, closes_at TEXT NOT NULL,
            winner TEXT, vote_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, closed_at TEXT
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS anime_poll_votes (
            poll_id TEXT NOT NULL REFERENCES anime_weekly_polls(id) ON DELETE CASCADE,
            voter_key TEXT NOT NULL, anime TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(poll_id, voter_key)
        )""")


def create_weekly_poll(options: list[str], *, week_key: str,
                       opens_at: datetime, closes_at: datetime) -> str:
    clean = list(dict.fromkeys(x.strip() for x in options if isinstance(x, str) and x.strip()))
    if len(clean) < 2:
        raise ValueError("a weekly poll needs at least two distinct anime options")
    if closes_at <= opens_at:
        raise ValueError("poll close time must be after open time")
    initialize_poll_tables()
    poll_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    with connect() as db:
        db.execute("""INSERT INTO anime_weekly_polls
            (id,week_key,options_json,status,opens_at,closes_at,created_at)
            VALUES(?,?,?,'open',?,?,?)""",
            (poll_id, week_key, json.dumps(clean), opens_at.isoformat(), closes_at.isoformat(), now))
    return poll_id


def cast_vote(poll_id: str, voter_key: str, anime: str) -> None:
    if not voter_key or len(voter_key) > 200:
        raise ValueError("a stable, non-empty voter key is required")
    now = datetime.now(timezone.utc)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        poll = db.execute("SELECT * FROM anime_weekly_polls WHERE id=?", (poll_id,)).fetchone()
        if not poll or poll["status"] != "open":
            raise ValueError("poll is missing or closed")
        if now < datetime.fromisoformat(poll["opens_at"]) or now >= datetime.fromisoformat(poll["closes_at"]):
            raise ValueError("poll is outside its voting window")
        if anime not in json.loads(poll["options_json"]):
            raise ValueError("vote is not one of this poll's options")
        db.execute("INSERT INTO anime_poll_votes(poll_id,voter_key,anime,created_at) VALUES(?,?,?,?)",
                   (poll_id, voter_key, anime, now.isoformat()))


def close_poll_and_select_winner(poll_id: str) -> dict:
    """Close once; ties resolve by original option order, never random drift."""
    now = datetime.now(timezone.utc).isoformat()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        poll = db.execute("SELECT * FROM anime_weekly_polls WHERE id=?", (poll_id,)).fetchone()
        if not poll:
            raise ValueError("poll does not exist")
        if poll["status"] == "closed":
            return {"poll_id": poll_id, "winner": poll["winner"], "votes": poll["vote_count"]}
        counts = {name: 0 for name in json.loads(poll["options_json"])}
        for row in db.execute("SELECT anime,COUNT(*) AS n FROM anime_poll_votes WHERE poll_id=? GROUP BY anime",
                              (poll_id,)).fetchall():
            counts[row["anime"]] = int(row["n"])
        winner = max(counts, key=lambda name: counts[name])
        total = sum(counts.values())
        db.execute("""UPDATE anime_weekly_polls SET status='closed',winner=?,vote_count=?,closed_at=?
                      WHERE id=? AND status='open'""", (winner, total, now, poll_id))
        return {"poll_id": poll_id, "winner": winner, "votes": total, "counts": counts}


def current_weekly_winner(week_key: str) -> str | None:
    initialize_poll_tables()
    with connect() as db:
        row = db.execute("SELECT winner FROM anime_weekly_polls WHERE week_key=? AND status='closed'",
                         (week_key,)).fetchone()
    return row["winner"] if row else None
