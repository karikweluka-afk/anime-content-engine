"""Idempotent persistence and recovery for recurring animated series episodes."""
from __future__ import annotations

import json
import os
from pathlib import Path

from app.database.database import connect


def save_story_continuity(story, episode, episode_number, *, path=None):
    update = episode.get("continuity_update") or {}
    story["continuity"] = {
        "episode_number": episode_number,
        "previous_recap": str(update.get("previous_recap") or episode.get("logline") or "")[:1200],
        "open_threads": [str(x)[:300] for x in update.get("open_threads", story["continuity"].get("open_threads", []))][:12],
    }
    path = Path(path or os.getenv("ANIMATION_STORY_BIBLE", "config/animated_comedy_story.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def recover_completed_episode(content_id, story, episode_number, budget, *, story_path=None, connect_fn=connect):
    """Repair continuity after a crash; never regenerate an already-published episode."""
    with connect_fn() as db:
        row = db.execute("SELECT status,metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
    if not row:
        return None
    status = row["status"]
    if status not in {"review_required", "published"}:
        return None
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
        if not isinstance(metadata, dict):
            raise ValueError("Stored episode metadata is not an object")
        episode = metadata.get("episode") or {}
        production = metadata.get("production") or {}
        if not isinstance(episode, dict) or not isinstance(production, dict):
            raise ValueError("Stored episode or production manifest is malformed")
        qa = production.get("qa") or {}
        if not isinstance(qa, dict):
            raise ValueError("Stored production QA is malformed")
        video_path = Path(production.get("video_path") or "")
        video_exists = video_path.is_file()
    except (TypeError, ValueError, OSError):
        metadata, episode, production, qa, video_exists = {}, {}, {}, {}, False
    if status == "published" and (not qa.get("ok") or not video_exists):
        raise RuntimeError(
            f"{content_id} is already published but its production record is incomplete; "
            "refusing to create a duplicate episode"
        )
    if not isinstance(episode, dict) or not qa.get("ok") or not video_exists:
        return None
    save_story_continuity(story, episode, episode_number, path=story_path)
    return {
        "content_id": content_id, "title": metadata.get("title") or episode.get("title"),
        "episode": episode_number, "status": status, "production": production,
        "budget": budget.snapshot(), "recovered_existing": True,
    }
