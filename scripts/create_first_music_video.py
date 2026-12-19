#!/usr/bin/env python3
"""Create one rights-cleared original SYSTEMA ULTIMUM instrumental music video.

This is a one-shot production command. It enables the free local procedural
music/art providers for this process only, renders one 3-minute visualizer, and
runs the same publication gate used by the uploader. It does not upload.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone

os.environ["MUSIC_ENABLED"] = "1"
os.environ.setdefault("MUSIC_DEFAULT_DURATION", "180")

from app.database.database import connect, initialize
from app.content.music_catalog import CharacterProfile, CharacterStore
from app.runtime.build import build_worker
from app.publishing.gate import PublishGate


CONTENT_ID = "music-systema-ultimum-ashen-warden-first-release"
TITLE = "THRONE OF ASH — Ashen Warden | Original Dark Anime Instrumental"

PROFILE = CharacterProfile(
    character="Ashen Warden",
    anime="SYSTEMA ULTIMUM",
    personality=(
        "A silent undead knight: disciplined, relentless, grief-hardened, "
        "and driven by a vow that outlived the kingdom that forged it."
    ),
    story=(
        "An original dark-fantasy myth about an armored warden crossing a "
        "dead empire, refusing both holy tyranny and the comfort of oblivion."
    ),
    emotional_state="loneliness becoming resolve; controlled rage; grim resilience",
    aesthetic="heavy-metal dark fantasy, black plate, crimson fractures, ruined cathedrals",
    musical_direction=(
        "Original instrumental only, dark industrial trap at 130 BPM, minor key, "
        "distorted sub-bass, heavy half-time drums, metallic bell tones, ominous "
        "choir-like pads and cinematic impacts. No vocals, samples, interpolation, "
        "recognizable melodies or imitation of named artists."
    ),
    primary_instruments=["distorted 808 sub-bass", "industrial kick", "metallic synth bells"],
    supporting_instruments=["dark minor-key pads", "cinematic percussion", "noise textures"],
    textures=["saturated bass", "distant choir-like synth", "metal impacts", "dark ambience"],
    excluded_instruments=["acoustic pop guitar", "bright major-key leads"],
    tags=["dark", "motivation", "workout", "industrial", "trap", "instrumental", "original"],
)


async def main() -> int:
    initialize()
    CharacterStore().upsert(PROFILE)
    metadata = {
        "original_work": True,
        "music": {
            "character": PROFILE.character,
            "anime": PROFILE.anime,
            "personality": PROFILE.personality,
            "story": PROFILE.story,
            "relationships": PROFILE.relationships,
            "emotional_state": PROFILE.emotional_state,
            "aesthetic": PROFILE.aesthetic,
            "musical_direction": PROFILE.musical_direction,
            "tags": PROFILE.tags,
        },
        "audience_classification": "not_made_for_kids",
        "ai_generated_media": True,
        "contains_synthetic_media": True,
    }
    now = datetime.now(timezone.utc).isoformat()
    with connect() as conn:
        existing = conn.execute(
            "SELECT status,metadata_json FROM content_items WHERE id=?", (CONTENT_ID,)
        ).fetchone()
        if existing and existing["status"] == "ready_to_publish":
            saved = json.loads(existing["metadata_json"] or "{}")
            video = (saved.get("video") or {}).get("video_path")
            if video:
                print(json.dumps({"status": "already_rendered", "content_id": CONTENT_ID,
                                  "video_path": video}, indent=2))
                return 0
        if existing:
            raise RuntimeError(
                f"{CONTENT_ID} already exists with status {existing['status']}; "
                "inspect it before retrying to avoid duplicate assets."
            )
        conn.execute(
            """INSERT INTO content_items
               (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (CONTENT_ID, "music_longform", TITLE, "planned", 70, 0,
             json.dumps(metadata, sort_keys=True), now, now),
        )

    worker = build_worker()
    handler = worker.handlers.get("produce_music")
    if handler is None:
        raise RuntimeError("Production worker did not register produce_music")
    result = await handler({"payload": {"content_id": CONTENT_ID}})
    video_path = result.get("video_path")
    if not video_path:
        raise RuntimeError(f"Music production did not return a video path: {result}")

    gate = PublishGate().check(CONTENT_ID, video_path)
    report = {
        "status": "ready_for_upload" if gate["ok"] else "blocked_by_publication_gate",
        "content_id": CONTENT_ID,
        "title": TITLE,
        "video_path": video_path,
        "duration_seconds": result.get("duration_seconds"),
        "publication_gate": gate,
        "upload_method": "YouTube Studio manual upload; OAuth API scope issue remains separate",
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if gate["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
