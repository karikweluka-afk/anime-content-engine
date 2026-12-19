"""Crash-safe persistence and recovery for the DEAD SERVER episode sequence."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.database.database import connect
from app.animation.comedy_series import STORY_FILE


def _story_path() -> Path:
    return Path(os.getenv("ANIMATION_STORY_BIBLE", str(STORY_FILE)))


def save_story_continuity(story: dict[str, Any], episode: dict[str, Any], episode_number: int) -> None:
    """Atomically advance the story bible only after a rendered episode passes QA."""
    if not isinstance(story, dict) or not isinstance(episode, dict):
        raise TypeError("story and episode must be objects")
    if int(episode_number) < 1:
        raise ValueError("episode_number must be positive")
    updated = json.loads(json.dumps(story))
    continuity = updated.setdefault("continuity", {})
    patch = episode.get("continuity_update") or {}
    if not isinstance(patch, dict):
        raise ValueError("continuity_update must be an object")
    continuity.update(patch)
    continuity["episode_number"] = int(episode_number)
    target = _story_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def recover_completed_episode(content_id: str, story: dict[str, Any], episode_number: int, budget=None):
    """Recover queued or rendered episodes without generating a duplicate episode."""
    with connect() as db:
        row = db.execute(
            "SELECT id,title,status,type,metadata_json FROM content_items WHERE id=?",
            (str(content_id),),
        ).fetchone()
        manifest_row = db.execute(
            "SELECT manifest_json FROM production_manifests WHERE content_id=?",
            (str(content_id),),
        ).fetchone()
    if row is None:
        return None

    status = str(row["status"] or "").lower()
    metadata = json.loads(row["metadata_json"] or "{}")
    episode = metadata.get("episode")
    production = metadata.get("production") if isinstance(metadata.get("production"), dict) else {}
    manifest = {}
    if manifest_row:
        manifest = json.loads(manifest_row["manifest_json"] or "{}")
        # The manifest is authoritative for render completion fields; retain
        # the script runner's queue identifiers and story metadata.
        production = {**production, **manifest}

    if status == "published":
        video_path = production.get("video_path")
        if not video_path or not Path(video_path).is_file():
            raise RuntimeError("Episode is already published but its production artifact is missing; refusing regeneration")
        raise RuntimeError("Episode is already published; refusing to regenerate or overwrite it")

    render_job_id = (
        (metadata.get("production") or {}).get("render_job_id")
        if isinstance(metadata.get("production"), dict) else None
    )
    render_job_id = render_job_id or (manifest.get("metadata") or {}).get("render_job_id")
    if not render_job_id:
        with connect() as db:
            queued = db.execute(
                "SELECT id FROM jobs WHERE type IN ('render_animation','render_short') "
                "AND json_extract(payload_json,'$.content_id')=? ORDER BY created_at DESC LIMIT 1",
                (str(content_id),),
            ).fetchone()
        render_job_id = queued["id"] if queued else None
    manifest_state = str(production.get("state") or "").lower()

    if (
        status in {"rendering", "assets_ready", "planned"}
        and manifest_state not in {"rendered", "ready_to_publish", "complete", "completed"}
        and (manifest_state in {"assets_queued", "assets_ready", "rendering"} or render_job_id)
    ):
        if render_job_id:
            from app.queue.queue import JobQueue
            render_job = JobQueue().get(render_job_id)
            if render_job and render_job.get("status") == "failed":
                return {
                    "content_id": str(content_id), "episode": int(episode_number),
                    "status": "failed", "render_job_id": render_job_id,
                    "recovered_existing": True,
                }
        return {
            "content_id": str(content_id), "episode": int(episode_number),
            "status": "rendering", "render_job_id": render_job_id,
            "recovered_existing": True,
        }

    if status not in {"ready_to_publish", "rendering", "assets_ready", "planned"}:
        return None
    video_path = production.get("video_path")
    qa = production.get("qa") if isinstance(production.get("qa"), dict) else {}
    completed_state = manifest_state in {"rendered", "ready_to_publish", "complete", "completed"}
    if (not isinstance(episode, dict) or not video_path or not Path(video_path).is_file()
            or qa.get("ok") is not True or not completed_state):
        return None

    episode_number = int(metadata.get("episode_number", episode_number))
    current_number = int((story.get("continuity") or {}).get("episode_number", 0))
    if episode_number == current_number + 1:
        save_story_continuity(story, episode, episode_number)
    elif episode_number > current_number + 1:
        raise RuntimeError("Episode continuity has a gap; refusing to skip missing episodes")

    metadata["production"] = production
    metadata["human_review_required"] = False
    with connect() as db:
        db.execute(
            "UPDATE content_items SET status='ready_to_publish',metadata_json=?,updated_at=datetime('now') WHERE id=?",
            (json.dumps(metadata, ensure_ascii=False, sort_keys=True), str(content_id)),
        )
    return {
        "content_id": str(content_id), "title": row["title"] or episode.get("title", ""),
        "episode": episode_number, "status": "ready_to_publish", "recovered_existing": True,
        "production": production, "budget": budget.snapshot() if budget is not None else None,
    }
