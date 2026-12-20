"""Generate one continuity-aware animated short and queue remote 2D rendering.

The controller queues rendering for a registered heavy worker. This script does
not render locally or bypass the automated publication admission gate.
"""
import argparse
import asyncio
import json
import re
from datetime import datetime, timezone

from app.animation.comedy_series import (
    AnimationBudget, AnimationSeriesLock, FreeOnlyRouter, episode_prompt,
    load_story, score_episode,
)
from app.animation.episode_store import recover_completed_episode
from app.database.database import connect, initialize
from app.production.engine import ProductionEngine
from app.providers.manager import ProviderManager


def _parse_json(raw):
    text = raw if isinstance(raw, str) else json.dumps(raw)
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip(), flags=re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Text provider did not return a JSON episode")
    return json.loads(text[start:end + 1])


async def _generate_one_locked(base_router=None):
    import os
    if os.getenv("ANIMATED_SHORTS_ENABLED", "0") != "1":
        raise RuntimeError("Set ANIMATED_SHORTS_ENABLED=1 to enable animated Shorts")
    initialize()
    budget = AnimationBudget()
    snapshot = budget.snapshot()
    story = load_story()
    from app.animation.systema import season_complete
    if season_complete(story):
        return {"status": "season_complete"}
    episode_number = int(story["continuity"].get("episode_number", 0)) + 1
    prefix = "systema-ultimum" if story.get("series_title") == "SYSTEMA ULTIMUM" else "animated-comedy"
    content_id = f"{prefix}-{episode_number:05d}"
    recovered = recover_completed_episode(content_id, story, episode_number, budget)
    if recovered:
        return recovered

    base_router = base_router or ProviderManager().load()
    router = FreeOnlyRouter(base_router)
    from app.analytics.feedback import FeedbackEngine
    feedback_guidance = FeedbackEngine(
        min_samples=int(os.getenv("FEEDBACK_MIN_SAMPLES", "3"))
    ).guidance_for(
        content_type="animated_comedy_short", medium="original",
        series=story["series_title"],
    )
    story_prompt = episode_prompt(story)
    if feedback_guidance:
        story_prompt += (
            "\n\nMEASURED CHANNEL PERFORMANCE GUIDANCE (editorial direction, not story facts):\n"
            + "\n".join(f"- {directive}" for directive in feedback_guidance)
            + "\nPreserve continuity and character identity; do not copy old dialogue or repeat a plot."
        )
    story_provider_id, response = await router.execute(
        "text_generation",
        {"prompt": story_prompt, "content_id": content_id, "_resource_units": 1},
        commercial_only=True,
    )
    episode = _parse_json(response.output)
    quality = score_episode(episode, story)
    if not quality["passed"]:
        raise RuntimeError("Episode rejected by creative QA: " + json.dumps(quality["checks"]))

    narration = str(episode["narration"]).strip()
    animation_scenes = episode.get("scenes")
    if not isinstance(animation_scenes, list) or not 3 <= len(animation_scenes) <= 7:
        raise ValueError("Episode must contain 3-7 fully specified animation scenes")

    now = datetime.now(timezone.utc).isoformat()
    planned_metadata = json.dumps({
        "series": story["series_title"], "episode_number": episode_number,
        "logline": episode.get("logline", ""), "episode": episode, "original_work": True,
        "creative_qa": quality, "story_provider_id": story_provider_id,
        "feedback_guidance": feedback_guidance, "human_review_required": False, "copyright_status": "unverified",
        "copyright_scan_status": "requires_review", "third_party_rights_cleared": False,
    }, ensure_ascii=False, sort_keys=True)
    with connect() as db:
        db.execute(
            """INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET type=excluded.type,title=excluded.title,status='planned',
                 priority=excluded.priority,spoiler_level=excluded.spoiler_level,
                 metadata_json=excluded.metadata_json,updated_at=excluded.updated_at""",
            (content_id, "animated_comedy_short", episode["title"], "planned", 75, 0,
             planned_metadata, now, now),
        )

    engine = ProductionEngine(router, work_dir="data/production/animated-comedy")
    result = await engine.produce_short(
        content_id, narration, target_seconds=55, animation_scenes=animation_scenes
    )
    with connect() as db:
        final_metadata = {
            "series": story["series_title"], "episode_number": episode_number,
            "title": episode["title"], "episode": episode, "creative_qa": quality,
            "story_provider_id": story_provider_id, "feedback_guidance": feedback_guidance,
            "production": result,
            "budget_snapshot": budget.snapshot(), "human_review_required": False,
            "original_work": True, "copyright_status": "pending", "copyright_scan_status": "pending",
            "media_provenance": result.get("media_provenance", {}),
            "third_party_content": result.get("media_provenance", {}).get("third_party_content", True),
            "third_party_rights_cleared": False,
            "policy_status": "pending",
            "audience_classification": "unknown",
            "audience_classification_status": "pending",
            "safety_scan_status": "pending",
            "ai_generated_media": result.get("media_provenance", {}).get("ai_generated_media", True),
            "contains_synthetic_media": True,
            "ai_disclosure_required": True,
            "ai_disclosure_status": "pending",
            "ai_disclosed": False,
        }
        production_state = str(result.get("state") or "rendering")
        existing = db.execute(
            "SELECT status,metadata_json FROM content_items WHERE id=?", (content_id,)
        ).fetchone()
        if existing and existing["status"] not in {"ready_to_publish", "published", "failed"}:
            merged_metadata = json.loads(existing["metadata_json"] or "{}")
            merged_metadata.update(final_metadata)
            db.execute(
                """UPDATE content_items SET status=?,metadata_json=?,updated_at=datetime('now')
                   WHERE id=? AND status NOT IN ('ready_to_publish','published','failed')""",
                (production_state, json.dumps(merged_metadata, ensure_ascii=False, sort_keys=True), content_id),
            )

    # Story continuity advances only after the remote render passes final QA.
    # recover_completed_episode prevents duplicate generation while it is queued.
    return {
        "content_id": content_id, "title": episode["title"], "episode": episode_number,
        "status": str(result.get("state") or "rendering"), "production": result, "budget": budget.snapshot(),
    }


async def generate_one(base_router=None):
    lock = AnimationSeriesLock()
    lock.acquire()
    try:
        return await _generate_one_locked(base_router)
    finally:
        lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-payout", type=str,
                        help="Manually attest a settled payout for future paid-generation budgeting")
    parser.add_argument("--source", default="YouTube", help="Platform/source of the settled payout")
    parser.add_argument("--reference", help="Unique payout or transaction reference")
    parser.add_argument("--evidence-reference", help="Reference to the settlement evidence kept by the operator")
    parser.add_argument("--confirm-settled", action="store_true",
                        help="Attest that the payout has actually settled; the application cannot verify platform payments")
    parser.add_argument("--run", action="store_true", help="Generate and render one short")
    parser.add_argument("--status", action="store_true", help="Show attested earnings and the provisional 30% cap")
    args = parser.parse_args()
    budget = AnimationBudget()
    if args.record_payout is not None:
        if not args.reference or not args.evidence_reference or not args.confirm_settled:
            parser.error("--record-payout requires --reference, --evidence-reference and --confirm-settled")
        budget.record_attested_payout(
            args.record_payout, source=args.source, reference=args.reference,
            evidence_reference=args.evidence_reference, operator_confirmed=True,
        )
        print("Recorded operator-attested settled payout. External payment records are not independently verified.")
    if args.status or not args.run:
        print(json.dumps(budget.snapshot(), indent=2))
    if args.run:
        print(json.dumps(asyncio.run(generate_one()), indent=2))


if __name__ == "__main__":
    main()

