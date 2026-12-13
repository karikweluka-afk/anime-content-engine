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
    """Recover a rendered episode even if the worker died before content metadata was finalized."""
    with connect() as db:
        row = db.execute(
            "SELECT id,title,status,metadata_json FROM content_items WHERE id=?",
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

    if status == "published":
        video_path = production.get("video_path")
        if not video_path or not Path(video_path).is_file():
            raise RuntimeError("Episode is already published but its production manifest is missing; reconcile manually")
        raise RuntimeError("Episode is already published; refusing to regenerate or overwrite it")

    # ProductionEngine persists the manifest before the script runner updates
    # content_items. Recover from that durable record if the process died in
    # the narrow interval between render completion and metadata finalization.
    if manifest_row:
        manifest = json.loads(manifest_row["manifest_json"] or "{}")
        if not production:
            production = manifest
    else:
        manifest = production

    if status not in {"review_required", "ready_to_publish", "planned", "rendering", "assets_ready"}:
        return None
    video_path = production.get("video_path")
    qa = production.get("qa") if isinstance(production.get("qa"), dict) else {}
    manifest_state = str(production.get("state") or "").lower()
    completed_state = manifest_state in {"ready_to_publish", "rendered", "complete", "completed"} or (status in {"review_required", "ready_to_publish"} and bool(production))
    if (not isinstance(episode, dict) or not video_path or not Path(video_path).is_file()
            or qa.get("ok") is not True or not completed_state):
        return None

    # Persist recovery state before updating the story bible, so a second crash
    # remains idempotent and the next run will not regenerate the episode.
    metadata["production"] = production
    metadata["human_review_required"] = True
    metadata["copyright_status"] = metadata.get("copyright_status", "unverified")
    metadata["copyright_scan_status"] = metadata.get("copyright_scan_status", "requires_review")
    metadata["third_party_rights_cleared"] = False if metadata.get("third_party_content", True) else metadata.get("third_party_rights_cleared", False)
    with connect() as db:
        db.execute(
            "UPDATE content_items SET status='review_required',metadata_json=?,updated_at=datetime('now') WHERE id=?",
            (json.dumps(metadata, ensure_ascii=False, sort_keys=True), str(content_id)),
        )
    save_story_continuity(story, episode, int(episode_number))
    return {
        "content_id": str(content_id), "title": row["title"] or episode.get("title", ""),
        "episode": int(episode_number), "status": "review_required", "recovered_existing": True,
        "production": production, "budget": budget.snapshot() if budget is not None else None,
    }
