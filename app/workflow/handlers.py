"""Durable stage handlers for the autonomous release-to-publish pipeline."""
import uuid
import hashlib
import json
import os
import time
from app.database.database import connect, PROJECT_ROOT
from app.content.planner import ContentPlanner
from app.content.intelligence import ContentIntelligence
from app.research.researcher import ResearchEngine
from app.scripts.generator import ScriptEngine
from app.production.engine import ProductionEngine
from app.youtube.metadata import VideoMetadata, build_video_metadata
from app.youtube.publisher import PublicationStore
from app.analytics.youtube import YouTubeAnalyticsClient
from app.analytics.store import AnalyticsStore
from app.analytics.feedback import FeedbackEngine
from app.content.music_catalog import CharacterStore, CharacterProfile
from app.content.music_pipeline import MusicPipeline
from app.production.longform import LongformEngine, CompilationEngine
from app.publishing.gate import PublishGate
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

def _safe_music_id(anime, character):
    def slug(value):
        value=re.sub(r"[^a-zA-Z0-9]+", "-", str(value)).strip("-").lower()
        return value[:80] or "unknown"
    return f"music-{slug(anime)}-{slug(character)}"


def _available_text_provider_ids(router):
    registry = getattr(router, "registry", None)
    if registry is None:
        return []
    try:
        rows = registry.available("text_generation", commercial_only=True)
    except TypeError:
        rows = registry.available("text_generation")
    return sorted(row["id"] for row in rows if isinstance(row, dict) and row.get("id"))


def _research_source_signature(conn, release_event_id):
    rows = conn.execute(
        """SELECT s.id,s.checksum
           FROM release_event_sources es
           JOIN sources s ON s.id=es.source_id
           WHERE es.release_event_id=?
           ORDER BY s.id""",
        (release_event_id,),
    ).fetchall()
    return [f"{row['id']}:{row['checksum'] or ''}" for row in rows]


class Workflow:
    def __init__(self, router, publisher=None, work_dir="data/production", monitor=None, analytics_client=None, analytics_store=None):
        self.router = router
        self.publisher = publisher
        self.publications = PublicationStore()
        self.production = ProductionEngine(router, work_dir=work_dir)
        self.monitor = monitor
        self.analytics_client = analytics_client or YouTubeAnalyticsClient()
        self.analytics_store = analytics_store or AnalyticsStore()
        self.music = MusicPipeline(router)
        self.publish_gate = PublishGate()
        self._music_view_count_cache_key = None
        self._music_view_count_cache_at = 0.0
        self._music_view_count_cache = {}

    def register(self, worker):
        worker.register("plan_content", self.plan_content)
        worker.register("research_release", self.research_release)
        worker.register("generate_script", self.generate_script)
        worker.register("produce_short", self.produce_short)
        worker.register("finalize_render", self.finalize_render)
        worker.register("recheck_held_publications", self.recheck_held_publications)
        worker.register("plan_animated_comedy", self.plan_animated_comedy)
        worker.register("produce_animated_comedy", self.produce_animated_comedy)
        worker.register("publish_youtube", self.publish_youtube)
        worker.register("poll_releases", self.poll_releases)
        worker.register("collect_analytics", self.collect_analytics)
        worker.register("analyze_performance", self.analyze_performance)
        worker.register("plan_music", self.plan_music)
        worker.register("produce_music", self.produce_music)
        worker.register("compile_music", self.compile_music)
        worker.register("compile_monthly_music_mix", self.compile_monthly_music_mix)
        worker.register("create_youtube_playlist", self.create_youtube_playlist)

    async def plan_content(self, job):
        ids = ContentPlanner().plan_recent(limit=int(job.get("payload", {}).get("limit", 20)))
        from app.queue.queue import JobQueue
        q = JobQueue()
        for cid in ids:
            q.enqueue("research_release", {"content_id": cid}, priority=80, idempotency_key=f"research:{cid}", compute_class="light")

        # Revisit blocked items only when a meaningful input changed: a new or
        # updated source, or a text provider becoming available after keys or
        # quota were restored. This avoids both permanent dead-ends and hourly
        # retry loops when the evidence itself has not improved.
        provider_ids = _available_text_provider_ids(self.router)
        with connect() as conn:
            blocked = conn.execute(
                """SELECT id,source_event_id,status,metadata_json FROM content_items
                   WHERE status IN ('research_blocked','script_blocked') ORDER BY updated_at ASC LIMIT ?""",
                (int(job.get("payload", {}).get("limit", 20)),),
            ).fetchall()
        for item in blocked:
            meta = json.loads(item["metadata_json"] or "{}")
            if item["status"] == "script_blocked":
                previous_providers = sorted(meta.get("script_provider_ids") or [])
                previous_sources = sorted(meta.get("script_source_signature") or [])
            else:
                previous_providers = sorted(meta.get("research_provider_ids") or [])
                previous_sources = sorted(meta.get("research_source_signature") or [])
            with connect() as conn:
                current_sources = _research_source_signature(conn, item["source_event_id"])
                active_rows = conn.execute(
                    """SELECT payload_json FROM jobs
                       WHERE type='research_release' AND status IN ('pending','running')"""
                ).fetchall()
            active = False
            for active_row in active_rows:
                try:
                    if json.loads(active_row["payload_json"] or "{}").get("content_id") == item["id"]:
                        active = True
                        break
                except (TypeError, ValueError):
                    continue
            if active or (previous_providers == provider_ids and previous_sources == current_sources):
                continue
            fingerprint = hashlib.sha256(
                json.dumps({"providers": provider_ids, "sources": current_sources}, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            q.enqueue(
                "research_release", {"content_id": item["id"]}, priority=80,
                idempotency_key=f"research-retry:{item['id']}:{fingerprint}",
                compute_class="light",
            )
        return ids

    async def research_release(self, job):
        content_id = job["payload"]["content_id"]
        with connect() as conn:
            item = conn.execute("SELECT source_event_id,status FROM content_items WHERE id=?", (content_id,)).fetchone()
        if not item:
            raise KeyError(content_id)
        research_result = await ResearchEngine(self.router).research(item["source_event_id"])
        provider_ids = _available_text_provider_ids(self.router)
        with connect() as conn:
            source_signature = _research_source_signature(conn, item["source_event_id"])
        if research_result.get("status") != "complete":
            with connect() as conn:
                current = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
                meta = json.loads(current["metadata_json"] or "{}") if current else {}
                meta["research_status"] = "insufficient_evidence"
                meta["research_result"] = research_result
                meta["research_provider_ids"] = provider_ids
                meta["research_source_signature"] = source_signature
                conn.execute(
                    "UPDATE content_items SET status='research_blocked', metadata_json=?, updated_at=datetime('now') WHERE id=?",
                    (json.dumps(meta, sort_keys=True), content_id),
                )
            return {"content_id": content_id, "status": "research_blocked", "facts_extracted": research_result.get("facts_extracted", 0)}
        intelligence = ContentIntelligence().analyze_and_persist(item["source_event_id"])
        with connect() as conn:
            current = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
            meta = json.loads(current["metadata_json"] or "{}") if current else {}
            meta["content_intelligence"] = intelligence
            meta["research_provider_ids"] = provider_ids
            meta["research_source_signature"] = source_signature
            conn.execute(
                "UPDATE content_items SET status='researched', spoiler_level=?, metadata_json=?, updated_at=datetime('now') WHERE id=?",
                (int(intelligence["spoiler_level"]), json.dumps(meta, sort_keys=True), content_id),
            )
        from app.queue.queue import JobQueue
        JobQueue().enqueue("generate_script", {"content_id": content_id}, priority=85, idempotency_key=f"script:{content_id}", compute_class="light")

    async def generate_script(self, job):
        content_id = job["payload"]["content_id"]
        with connect() as conn:
            item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
        if not item:
            raise KeyError(content_id)
        try:
            result = await ScriptEngine(self.router).generate(dict(item))
        except Exception as exc:
            provider_ids = _available_text_provider_ids(self.router)
            with connect() as conn:
                source_signature = _research_source_signature(conn, item["source_event_id"])
                current = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
                meta = json.loads(current["metadata_json"] or "{}") if current else {}
                meta["script_status"] = "blocked"
                meta["script_error"] = str(exc)[:1000]
                meta["script_provider_ids"] = provider_ids
                meta["script_source_signature"] = source_signature
                conn.execute(
                    "UPDATE content_items SET status='script_blocked',metadata_json=?,updated_at=datetime('now') WHERE id=?",
                    (json.dumps(meta, sort_keys=True), content_id),
                )
            raise
        with connect() as conn:
            source_signature = _research_source_signature(conn, item["source_event_id"])
            current = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
            meta = json.loads(current["metadata_json"] or "{}") if current else {}
            meta["script_status"] = "complete"
            meta["script_error"] = None
            meta["script_provider_ids"] = _available_text_provider_ids(self.router)
            meta["script_source_signature"] = source_signature
            meta["script_evidence_complete"] = bool(result.get("evidence_complete"))
            meta["script_angle"] = result.get("angle", "recap")
            meta["script_revision"] = result.get("revision")
            meta["script_hook"] = result.get("hook", "")
            meta["script_outro"] = result.get("outro", "")
            meta["script_feedback_guidance"] = result.get("feedback_guidance", [])
            from app.youtube.metadata import build_video_metadata
            medium = meta.get("medium") or ("manga" if item["type"] == "chapter_summary" else "anime")
            youtube_meta = build_video_metadata(
                title=result.get("title") or item["title"], fallback_title=item["title"],
                hook=result.get("hook", ""), summary=result.get("outro", ""),
                series=meta.get("series_title", ""), medium=medium,
                angle=result.get("angle", "recap"), tags=meta.get("tags", []),
                privacy=meta.get("privacy_status", "private"), is_short=True,
            )
            meta["script_title_original"] = result.get("title") or item["title"]
            meta["youtube_title"] = youtube_meta.title
            meta["description"] = youtube_meta.description
            meta["tags"] = youtube_meta.tags
            hook_text = str(result.get("hook", "")).strip().lower()
            title_text = youtube_meta.title.strip().lower()
            meta["script_hook_type"] = (
                "question" if "?" in hook_text else
                "contrast" if any(word in hook_text for word in ("but", "yet", "instead", "however")) else
                "curiosity" if any(word in hook_text for word in ("secret", "until", "impossible", "never")) else
                "direct_statement"
            )
            meta["script_title_pattern"] = (
                "question" if title_text.endswith("?") or title_text.startswith(("why ", "how ", "what ", "who ")) else
                "numbered" if re.match(r"^\\d+", title_text) else
                "colon_setup" if ":" in title_text else
                "statement"
            )
            conn.execute("UPDATE content_items SET title=?,status='scripted',metadata_json=?,updated_at=datetime('now') WHERE id=?", (youtube_meta.title, json.dumps(meta, sort_keys=True), content_id))
        from app.queue.queue import JobQueue
        draft_id = result["draft_id"]
        JobQueue().enqueue(
            "produce_short",
            {"content_id": content_id, "draft_id": draft_id},
            priority=70,
            idempotency_key=f"short:{content_id}:{draft_id}",
            compute_class="light",
        )

    async def produce_short(self, job):
        content_id = job["payload"]["content_id"]
        with connect() as conn:
            draft = conn.execute("SELECT * FROM script_drafts WHERE id=?", (job["payload"]["draft_id"],)).fetchone()
        if not draft:
            raise KeyError(job["payload"]["draft_id"])
        with connect() as conn:
            item = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
        meta = json.loads(item["metadata_json"] or "{}") if item else {}
        if os.getenv("REQUIRE_SCRIPT_EVIDENCE", "1") == "1" and not meta.get("script_evidence_complete", False):
            raise RuntimeError("Script evidence gate failed: draft is not fully traceable to research evidence")
        # ProductionEngine returns after enqueueing a remote render. The
        # finalize_render stage performs checksum, media QA, and admission.
        return await self.production.produce_short(
            content_id, draft["narration"],
            target_seconds=int(draft["estimated_seconds"]),
        )

    async def finalize_render(self, job):
        payload = job.get("payload") or {}
        content_id = str(payload.get("content_id") or "")
        render_job_id = str(payload.get("render_job_id") or "")
        if not content_id or not render_job_id:
            raise ValueError("Finalize job is missing content_id or render_job_id")
        manifest = self.production.finalize_render(
            content_id=content_id,
            render_job_id=render_job_id,
            render_result=payload.get("render_result"),
        )
        video_path = manifest.get("video_path")
        gate = self.publish_gate.check(content_id, video_path)
        if gate.get("ok") is True:
            from app.queue.queue import JobQueue
            publish_job_id = JobQueue().enqueue(
                "publish_youtube",
                {"content_id": content_id, "video_path": video_path},
                priority=60,
                idempotency_key=f"publish-youtube:{content_id}",
                compute_class="light",
            )
            return {"status": "publication_queued", "publish_job_id": publish_job_id}
        # Automated checks are fail-closed. No reviewer queue or manual
        # approval endpoint is created; a future evidence update may re-run
        # the admission check and enqueue publication.
        return {"status": "held_by_automated_gate", "errors": gate.get("errors", [])}


    async def recheck_held_publications(self, job):
        """Automatically re-admit previously held content when evidence changes."""
        if self.publisher is None:
            return {"status": "disabled", "reason": "YouTube publisher is not configured"}
        from pathlib import Path
        from app.queue.queue import JobQueue
        with connect() as conn:
            items = conn.execute(
                "SELECT id FROM content_items WHERE status='ready_to_publish' ORDER BY updated_at"
            ).fetchall()
            assets = conn.execute(
                "SELECT asset_type,uri,metadata_json FROM assets WHERE asset_type='video' ORDER BY created_at DESC"
            ).fetchall()
            publications = conn.execute(
                "SELECT content_item_id,status FROM publications WHERE platform='youtube'"
            ).fetchall()
            publish_jobs = conn.execute(
                "SELECT id,status,payload_json FROM jobs WHERE type='publish_youtube'"
            ).fetchall()

        publication_state = {row["content_item_id"]: row["status"] for row in publications}
        pending = set()
        attempts = {}
        for row in publish_jobs:
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                continue
            cid = str(payload.get("content_id") or "")
            if not cid:
                continue
            attempts[cid] = attempts.get(cid, 0) + 1
            if row["status"] in {"pending", "running"}:
                pending.add(cid)

        videos = {}
        for asset in assets:
            try:
                metadata = json.loads(asset["metadata_json"] or "{}")
            except (TypeError, ValueError):
                continue
            cid = str(metadata.get("content_id") or "")
            if cid:
                videos.setdefault(cid, asset["uri"])

        queued, held, skipped = [], [], []
        queue = JobQueue()
        for item in items:
            cid = str(item["id"])
            if publication_state.get(cid) in {"published", "publishing"} or cid in pending:
                skipped.append(cid)
                continue
            video_path = videos.get(cid)
            if not video_path or not Path(video_path).is_file():
                held.append({"content_id": cid, "errors": ["verified video asset is missing"]})
                continue
            admission = self.publish_gate.check(cid, video_path)
            if not admission.get("ok"):
                held.append({"content_id": cid, "errors": admission.get("errors", [])})
                continue
            attempt = attempts.get(cid, 0) + 1
            job_id = queue.enqueue(
                "publish_youtube",
                {"content_id": cid, "video_path": video_path},
                priority=60,
                idempotency_key=f"publish-youtube:{cid}:attempt:{attempt}",
                compute_class="light",
            )
            queued.append({"content_id": cid, "job_id": job_id})
        return {"queued": queued, "held": held, "skipped": skipped}


    async def plan_animated_comedy(self, job):
        """Queue at most one episode per UTC day when the feature is enabled."""
        if os.getenv("ANIMATED_SHORTS_ENABLED", "0") != "1":
            return {"status": "disabled"}
        from app.animation.comedy_series import AnimationBudget, load_story
        from app.animation.systema import season_complete
        if season_complete(load_story()):
            return {"status": "season_complete"}
        snapshot = AnimationBudget().snapshot()
        from app.queue.queue import JobQueue
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        job_id = JobQueue().enqueue(
            "produce_animated_comedy", {}, priority=75,
            idempotency_key=f"animated-comedy:{day}", compute_class="light",
        )
        return {"status": "queued", "job_id": job_id, "budget": snapshot}

    async def produce_animated_comedy(self, job):
        if os.getenv("ANIMATED_SHORTS_ENABLED", "0") != "1":
            return {"status": "disabled"}
        from scripts.animated_shorts import generate_one
        return await generate_one(self.router)

    async def poll_releases(self, job):
        if self.monitor is None:
            raise RuntimeError("Release monitor is not configured")
        result = await self.monitor.poll_once()
        if result.get("errors") and result.get("inserted", 0) == 0:
            exc = RuntimeError("All release monitors failed: " + str(result["errors"]))
            exc.retryable = True
            raise exc
        # Newly inserted events are converted into content by the planner job.
        from app.queue.queue import JobQueue
        JobQueue().enqueue("plan_content", {"limit": 20}, priority=90, idempotency_key=f"plan-content:{datetime.utcnow().strftime('%Y-%m-%d-%H')}", compute_class="light")
        return result

    async def collect_analytics(self, job):
        channel_id = job.get("payload", {}).get("channel_id") or os.getenv("YOUTUBE_CHANNEL_ID")
        if not channel_id:
            raise RuntimeError("YOUTUBE_CHANNEL_ID is required for analytics collection")
        reporting_result, reporting_error = {}, None
        daily_count = reach_count = 0
        if os.getenv("YOUTUBE_REPORTING_ENABLED", "1") == "1":
            try:
                from app.analytics.reporting import YouTubeReportingClient
                reporting_result = await YouTubeReportingClient().sync_channel_reports(channel_id, self.analytics_store)
                daily_count = int(reporting_result.get("daily_rows", 0))
                reach_count = int(reporting_result.get("reach_rows", 0))
            except Exception as exc:
                reporting_error = str(exc)[:800]
        # Reporting API bulk reports are delayed by up to roughly 48 hours.
        # Fall back to Analytics API only until daily data has started arriving.
        top_videos = self.analytics_store.top_videos(channel_id, days=28, limit=50)
        fallback_error = None
        if not top_videos:
            try:
                rows = await self.analytics_client.query_video_daily(channel_id)
                daily_count += self.analytics_store.upsert_rows(channel_id, rows)
                top_videos = self.analytics_store.top_videos(channel_id, days=28, limit=50)
            except Exception as exc:
                fallback_error = str(exc)[:800]
        detail_limit = max(0, min(20, int(os.getenv("ANALYTICS_DETAIL_VIDEO_LIMIT", "10"))))
        detail_candidates = self.analytics_store.videos_due_for_detail(channel_id, limit=detail_limit)
        retention_count = discovery_count = segment_count = checked = 0
        detail_errors = []
        for video in detail_candidates:
            video_id = str(video["video_id"])
            if not self.analytics_store.retention_due(channel_id, video_id):
                continue
            checked += 1
            reports = [
                ("retention", self.analytics_client.query_video_retention, (channel_id, video_id)),
                ("discovery", self.analytics_client.query_video_discovery, (channel_id, video_id)),
                ("subscribedStatus", self.analytics_client.query_video_audience, (channel_id, video_id)),
                ("country", self.analytics_client.query_video_geography, (channel_id, video_id)),
                ("deviceType", self.analytics_client.query_video_device, (channel_id, video_id)),
            ]
            video_errors = []
            for report_type, query, args in reports:
                try:
                    report_rows = await query(*args)
                    if report_type == "retention":
                        retention_count += self.analytics_store.upsert_retention_rows(channel_id, video_id, report_rows)
                    elif report_type == "discovery":
                        discovery_count += self.analytics_store.upsert_discovery_rows(channel_id, video_id, report_rows)
                    else:
                        segment_count += self.analytics_store.upsert_segments(channel_id, video_id, report_type, report_rows)
                except Exception as exc:
                    video_errors.append({"report": report_type, "error": str(exc)[:400]})
            if video_errors:
                self.analytics_store.record_retention_run(channel_id, video_id, "error", json.dumps(video_errors))
                detail_errors.append({"video_id": video_id, "errors": video_errors})
            else:
                self.analytics_store.record_retention_run(channel_id, video_id, "success")
        result = {
            "rows": daily_count, "reach_rows": reach_count, "channel_id": channel_id,
            "reporting_api": reporting_result, "reporting_error": reporting_error,
            "analytics_api_fallback_error": fallback_error,
            "retention_rows": retention_count, "discovery_rows": discovery_count,
            "audience_segment_rows": segment_count, "detail_videos_checked": checked,
            "detail_video_candidates": len(detail_candidates),
            "detail_errors": detail_errors,
        }
        from app.queue.queue import JobQueue
        JobQueue().enqueue("analyze_performance", {"channel_id": channel_id}, priority=40, idempotency_key=f"analyze:{channel_id}:{datetime.utcnow().strftime('%Y-%m-%d')}", compute_class="light")
        return result

    async def analyze_performance(self, job):
        channel_id = job.get("payload", {}).get("channel_id") or os.getenv("YOUTUBE_CHANNEL_ID")
        return FeedbackEngine(min_samples=int(os.getenv("FEEDBACK_MIN_SAMPLES", "3"))).run(channel_id)


    async def plan_music(self, job):
        if os.getenv("MUSIC_ENABLED", "0") != "1":
            return {"status": "disabled", "reason": "MUSIC_ENABLED is not set to 1"}
        payload = job.get("payload", {})
        limit = int(payload.get("limit", 5))
        force = bool(payload.get("force", False))
        created=[]
        with connect() as conn:
            profiles=conn.execute("SELECT * FROM character_profiles ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        from app.queue.queue import JobQueue
        q=JobQueue()
        for p in profiles:
            cid=_safe_music_id(p['anime'], p['character'])
            if force:
                cid = f"{cid}-{uuid.uuid4().hex[:8]}"
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                exists=conn.execute("SELECT id FROM content_items WHERE id=?",(cid,)).fetchone()
                if exists:
                    conn.execute("COMMIT")
                    continue
                meta={"music": {"character":p["character"],"anime":p["anime"],"personality":p["personality"],"story":p["story"],"relationships":p["relationships"],"emotional_state":p["emotional_state"],"aesthetic":p["aesthetic"],"musical_direction":p["musical_direction"],"tags":json.loads(p["tags_json"] or "[]")}}
                conn.execute("INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,datetime('now'),datetime('now'))",(cid,"music_longform",f"{p['character']} — {p['anime']}","planned",70,0,json.dumps(meta,sort_keys=True)))
                q.enqueue_conn(conn, "produce_music", {"content_id":cid}, priority=70, idempotency_key=f"music:{cid}", compute_class="music")
                conn.execute("COMMIT")
                created.append(cid)
        return created

    async def produce_music(self, job):
        if os.getenv("MUSIC_ENABLED", "0") != "1":
            return {"status": "disabled", "reason": "MUSIC_ENABLED is not set to 1"}
        cid=job["payload"]["content_id"]
        with connect() as conn:
            item=conn.execute("SELECT * FROM content_items WHERE id=?",(cid,)).fetchone()
        if not item: raise KeyError(cid)
        meta=json.loads(item["metadata_json"] or "{}")
        m=meta.get("music") or {}
        profile=CharacterProfile(m["character"],m["anime"],m.get("personality",""),m.get("story",""),m.get("relationships",""),m.get("emotional_state",""),m.get("aesthetic",""),m.get("musical_direction",""),tags=m.get("tags") or [])
        from app.content.music_genres import classify_profile_genres
        music_genres = classify_profile_genres(
            profile.tags, profile.emotional_state, profile.personality, profile.story,
            profile.musical_direction, profile.aesthetic,
        )
        music_providers = []
        registry = getattr(self.router, "registry", None)
        if registry is not None:
            try:
                music_providers = registry.available("music_generation", commercial_only=True)
            except TypeError:
                music_providers = registry.available("music_generation")
        procedural_primary = bool(music_providers and music_providers[0].get("id") == "procedural-music")
        duration = int(os.getenv("MUSIC_DEFAULT_DURATION", "180"))
        # The local fallback is instrumental by design; do not spend scarce LLM
        # quota generating lyrics that the synthesizer cannot perform.
        lyrics = "" if procedural_primary else await self.music.generate_lyrics(profile,self.router,duration=duration,content_id=cid)
        with connect() as conn:
            conn.execute("UPDATE content_items SET metadata_json=?,updated_at=datetime('now') WHERE id=?",(json.dumps({**meta,"lyrics":lyrics},sort_keys=True),cid))
        original_work = profile.anime.strip().casefold() == "systema ultimum"
        result=await self.music.create_song(profile,lyrics=lyrics,title=item["title"],duration=duration,content_id=cid,original_work=original_work)
        thumbnail_prompt = (
            f"Create distinct original symbolic album artwork exploring themes associated with {profile.character} from {profile.anime}; "
            f"aesthetic: {profile.aesthetic}. Do not depict the named character, copy any costume, face, logo, emblem, recognizable scene, "
            "or existing artwork. Use an original visual metaphor and no text."
        )
        packaging_guidance = result.get("feedback_guidance", [])
        if packaging_guidance:
            thumbnail_prompt += (
                "\n\nMeasured packaging guidance: "
                + " ".join(packaging_guidance)
                + " Keep one unmistakable focal subject and strong foreground/background separation."
            )
        image = await self.music.engine.create_thumbnail(
            cid, prompt=thumbnail_prompt, title=item["title"],
            subtitle=getattr(profile, "character", "Original dark anime music"),
        )
        video=self.music.engine.render_visualizer(cid,result["audio_path"],image_path=image["path"])
        qa=self.music.engine.validate(video["video_path"],min_seconds=max(30,int(os.getenv("MUSIC_MIN_SECONDS","60"))))
        if not qa["ok"]:
            exc=RuntimeError("Long-form music QA failed: "+"; ".join(qa["errors"])); exc.retryable=False; raise exc
        rights_cleared = bool(original_work and video.get("rights_cleared"))
        with connect() as conn:
            meta.update({"lyrics":lyrics,"music_result":result,"music_mode":"instrumental_procedural" if procedural_primary else "provider_generated","genre":music_genres[0],"genres":music_genres,"tags":profile.tags,"thumbnail":image,"video":video,
                         "original_work":rights_cleared,
                         "copyright_status":"original" if rights_cleared else "unverified",
                         "copyright_scan_status":"not_needed_original" if rights_cleared else "requires_review",
                         "third_party_content":not rights_cleared,"third_party_rights_cleared":False,
                         "policy_status":"pass","audience_classification":"not_made_for_kids","spam_risk":False,"deceptive_risk":False,"human_review_required":True,
                         "ai_generated_media":True,"contains_synthetic_media":True,
                         "ai_disclosure_required":True,"ai_disclosure_status":"pending"})
            conn.execute("UPDATE content_items SET status='ready_to_publish',metadata_json=?,updated_at=datetime('now') WHERE id=?",(json.dumps(meta,sort_keys=True),cid))
        # Rights review must approve the release before a publish job exists.
        return {"content_id":cid,"video_path":video["video_path"],"duration_seconds":video["duration_seconds"]}

    async def compile_monthly_music_mix(self, job):
        """Create one monthly compilation per genre from the most-viewed published tracks."""
        from app.content.music_genres import GENRES, normalize_genre, classify_profile_genres
        payload = job.get("payload", {})
        genre = normalize_genre(payload.get("genre"))
        target_seconds = int(payload.get("target_seconds") or os.getenv("MUSIC_MIX_TARGET_SECONDS", "1800"))
        if not 1800 <= target_seconds <= 3600:
            raise ValueError("MUSIC_MIX_TARGET_SECONDS must be between 1800 and 3600")
        channel_id = payload.get("channel_id") or os.getenv("YOUTUBE_CHANNEL_ID")
        if not channel_id:
            raise RuntimeError("YOUTUBE_CHANNEL_ID is required to rank monthly music mixes by views")
        month = str(payload.get("month") or datetime.now(timezone.utc).strftime("%Y-%m"))
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("month must use YYYY-MM format")

        with connect() as conn:
            rows = conn.execute(
                """SELECT c.id,c.title,c.metadata_json,v.video_path,v.duration_seconds,
                          p.external_id AS youtube_video_id
                   FROM content_items c
                   JOIN publications p ON p.content_item_id=c.id AND p.platform='youtube'
                        AND p.status='published' AND p.external_id IS NOT NULL
                   JOIN longform_videos v ON v.content_id=c.id AND v.status='rendered'
                   WHERE c.type='music_longform' AND c.status IN ('ready_to_publish','published')""",
            ).fetchall()
        published_video_ids = [str(row["youtube_video_id"]) for row in rows]
        # All genre jobs in this worker share the same public-view snapshot.
        # Without this cache, a 39-category schedule would repeat identical
        # videos.list requests once per genre and burn API quota unnecessarily.
        cache_key = tuple(sorted(published_video_ids))
        cache_ttl = max(60, int(os.getenv("MUSIC_VIEW_COUNT_CACHE_SECONDS", "21600")))
        now_monotonic = time.monotonic()
        if (
            cache_key
            and cache_key == self._music_view_count_cache_key
            and now_monotonic - self._music_view_count_cache_at < cache_ttl
        ):
            views_by_video = dict(self._music_view_count_cache)
        else:
            views_by_video = {}
            # Query only published music IDs, in batches of 50, so other channel
            # uploads cannot crowd these tracks out of the YouTube API result limit.
            for offset in range(0, len(published_video_ids), 50):
                batch = published_video_ids[offset:offset + 50]
                stats_rows = await self.analytics_client.query_video_view_counts(batch)
                views_by_video.update({
                    str(row.get("video")): float(row.get("views") or 0)
                    for row in stats_rows if row.get("video")
                })
            if cache_key:
                self._music_view_count_cache_key = cache_key
                self._music_view_count_cache_at = now_monotonic
                self._music_view_count_cache = dict(views_by_video)

        eligible = []
        for row in rows:
            meta = json.loads(row["metadata_json"] or "{}")
            music = meta.get("music") or {}
            stored_genres = meta.get("genres") or music.get("genres")
            try:
                if stored_genres:
                    if isinstance(stored_genres, str):
                        stored_genres = [stored_genres]
                    row_genres = {normalize_genre(value) for value in stored_genres}
                else:
                    # Older releases stored only one primary genre. Reclassify
                    # their saved profile fields to add strong secondary tags,
                    # while preserving the original primary category.
                    row_genres = set()
                    legacy_genre = meta.get("genre") or music.get("genre")
                    if legacy_genre:
                        try:
                            row_genres.add(normalize_genre(legacy_genre))
                        except ValueError:
                            pass
                    inferred_genres = classify_profile_genres(
                        music.get("tags"), music.get("emotional_state"), music.get("personality"),
                        music.get("story"), music.get("musical_direction"), music.get("aesthetic"),
                    )
                    if inferred_genres != ["other"] or not row_genres:
                        row_genres.update(inferred_genres)
            except ValueError:
                # An invalid explicit category is not silently misfiled.
                continue
            video_id = str(row["youtube_video_id"])
            views = views_by_video.get(video_id, 0.0)
            # Zero-view releases are still valid candidates. Only omit a video
            # when the statistics response did not contain its ID at all.
            if genre in row_genres and video_id in views_by_video and Path(row["video_path"]).is_file():
                eligible.append({**dict(row), "lifetime_views": views})
        eligible.sort(key=lambda item: (-item["lifetime_views"], item["id"]))
        selected = []
        duration_total = 0.0
        for item in eligible[:50]:
            selected.append(item)
            duration_total += float(item["duration_seconds"] or 0)
            if duration_total >= target_seconds:
                break

        # Create a companion private YouTube playlist from the same ranked
        # selection. This remains useful even when there is not enough runtime
        # for a 30-minute compilation. Stable IDs and queue idempotency prevent
        # duplicate monthly playlists after worker restarts/retries.
        playlist_id = None
        playlist_status = "not_created"
        if len(selected) >= 2:
            import uuid
            from app.queue.queue import JobQueue
            playlist_id = str(uuid.uuid5(
                uuid.NAMESPACE_URL, f"anime-content-engine:{channel_id}:{genre}:{month}"
            ))
            playlist_title = f"{GENRES[genre]['label']} — Top Anime Music — {month}"
            playlist_description = (
                f"Monthly {GENRES[genre]['label'].lower()} collection, ranked by lifetime "
                "public YouTube views. Includes distinct published tracks from this channel."
            )
            privacy = os.getenv("MUSIC_MONTHLY_PLAYLIST_PRIVACY", "private").strip().lower()
            if privacy not in {"private", "unlisted", "public"}:
                raise ValueError("MUSIC_MONTHLY_PLAYLIST_PRIVACY must be private, unlisted or public")
            now_iso = datetime.now(timezone.utc).isoformat()
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """INSERT OR IGNORE INTO youtube_playlists
                       (id,title,description,privacy_status,status,content_ids_json,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (playlist_id, playlist_title, playlist_description, privacy, "queued",
                     json.dumps([item["id"] for item in selected]), now_iso, now_iso),
                )
                existing_playlist = conn.execute(
                    "SELECT status FROM youtube_playlists WHERE id=?", (playlist_id,)
                ).fetchone()
                playlist_status = existing_playlist["status"]
                if playlist_status in {"queued", "retrying", "partial"}:
                    JobQueue().enqueue_conn(
                        conn, "create_youtube_playlist", {"playlist_id": playlist_id},
                        priority=55, idempotency_key=f"monthly-youtube-playlist:{playlist_id}",
                        compute_class="light",
                    )
                conn.execute("COMMIT")

        if len(selected) < 2 or duration_total < target_seconds:
            return {
                "status": "skipped_insufficient_catalog",
                "genre": genre,
                "month": month,
                "eligible_tracks": len(eligible),
                "selected_tracks": len(selected),
                "available_seconds": round(duration_total, 2),
                "required_seconds": target_seconds,
                "reason": "Not enough distinct, published, view-ranked tracks in this genre to fill the requested mix",
                "playlist_id": playlist_id,
                "playlist_status": playlist_status,
            }

        ids = [item["id"] for item in selected]
        title = f"{GENRES[genre]['label']} Anime Music Mix — {month}"
        description = (
            f"A {target_seconds // 60}-minute {GENRES[genre]['label'].lower()} mix featuring "
            "the highest-viewed eligible original music releases in this genre using lifetime public "
            "YouTube view counts. Track selection is ranked by view count. "
            "All tracks remain subject to rights and publication review."
        )
        result = await self.compile_music({
            "payload": {
                "content_ids": ids,
                "title": title,
                "description": description,
                "genre": genre,
                "mix_month": month,
                "selected_view_counts": {item["id"]: item["lifetime_views"] for item in selected},
                "target_seconds": target_seconds,
            }
        })
        return {**result, "status": result.get("status", "created"), "genre": genre,
                "month": month, "selected_tracks": len(ids),
                "playlist_id": playlist_id, "playlist_status": playlist_status,
                "selection": [{"content_id": x["id"], "views": x["lifetime_views"]} for x in selected]}

    async def compile_music(self, job):
        payload = job.get("payload", {})
        content_ids = list(dict.fromkeys(str(x) for x in payload.get("content_ids", [])))
        title = str(payload.get("title") or "Anime music compilation").strip()
        description = str(payload.get("description") or "")
        genre = payload.get("genre")
        mix_month = payload.get("mix_month")
        selected_view_counts = payload.get("selected_view_counts") or {}
        if len(content_ids) < 2 or len(content_ids) > 50:
            raise ValueError("A compilation requires between 2 and 50 unique music releases")
        if not title or len(title) > 100 or len(description) > 5000:
            raise ValueError("Compilation title/description exceeds YouTube metadata limits")

        digest = hashlib.sha256((title + "|" + "|".join(sorted(content_ids))).encode("utf-8")).hexdigest()[:20]
        compilation_content_id = f"mix-{digest}"
        output_dir = PROJECT_ROOT / "data" / "longform" / "compilations"
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{compilation_content_id}.mp4"

        with connect() as conn:
            existing_item = conn.execute(
                "SELECT id,status FROM content_items WHERE id=?",
                (compilation_content_id,),
            ).fetchone()
            if existing_item:
                return {"content_id": compilation_content_id, "status": existing_item["status"], "existing": True}

            placeholders = ",".join("?" for _ in content_ids)
            rows = conn.execute(
                f"""SELECT c.id,v.video_path
                    FROM content_items c
                    JOIN longform_videos v ON v.content_id=c.id
                    WHERE c.type='music_longform' AND c.status IN ('ready_to_publish','published')
                      AND c.id IN ({placeholders}) AND v.status='rendered'""",
                content_ids,
            ).fetchall()
        by_id = {row["id"]: row["video_path"] for row in rows}
        missing = [cid for cid in content_ids if cid not in by_id or not Path(by_id[cid]).is_file()]
        if missing:
            raise ValueError("These music releases are missing rendered video files: " + ", ".join(missing))
        video_paths = [by_id[cid] for cid in content_ids]

        with connect() as conn:
            existing_compilation = conn.execute(
                "SELECT id FROM compilations WHERE output_path=?",
                (str(output_path),),
            ).fetchone()
        mix_target_seconds = int(payload.get("target_seconds") or os.getenv("MUSIC_MIX_TARGET_SECONDS", "1800"))
        if not 1800 <= mix_target_seconds <= 3600:
            raise ValueError("MUSIC_MIX_TARGET_SECONDS must be between 1800 and 3600")
        if not existing_compilation or not output_path.is_file():
            CompilationEngine().compile(str(output_path), video_paths, target_seconds=mix_target_seconds)
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not create the requested compilation")
        mix_qa = LongformEngine(self.router).validate(
            output_path, min_seconds=max(1, mix_target_seconds - 2),
        )
        if not mix_qa["ok"]:
            raise RuntimeError("Music mix QA failed: " + "; ".join(mix_qa["errors"]))

        with connect() as conn:
            compilation = conn.execute(
                "SELECT id,duration_seconds FROM compilations WHERE output_path=? ORDER BY created_at DESC LIMIT 1",
                (str(output_path),),
            ).fetchone()
            meta = {
                "youtube_title": title,
                "description": description,
                "video_path": str(output_path),
                "compilation_id": compilation["id"] if compilation else None,
                "source_content_ids": content_ids,
                "genre": genre,
                "mix_month": mix_month,
                "selected_view_counts": selected_view_counts,
                "copyright_status": "unverified",
                "copyright_scan_status": "requires_review",
                "third_party_content": True,
                "third_party_rights_cleared": False,
                "policy_status": "pass",
                "audience_classification": "not_made_for_kids",
                "spam_risk": False,
                "deceptive_risk": False,
                "human_review_required": True,
                "ai_disclosure_required": False,
            }
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """INSERT OR IGNORE INTO content_items
                   (id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (compilation_content_id, "music_compilation", title, "ready_to_publish", 65, 0,
                 json.dumps(meta, sort_keys=True), now, now),
            )
        return {
            "content_id": compilation_content_id,
            "video_path": str(output_path),
            "duration_seconds": compilation["duration_seconds"] if compilation else None,
            "source_count": len(content_ids),
        }


    async def create_youtube_playlist(self, job):
        playlist_id = job["payload"]["playlist_id"]
        with connect() as conn:
            playlist = conn.execute("SELECT * FROM youtube_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not playlist:
            raise KeyError(playlist_id)
        if self.publisher is None or not hasattr(self.publisher, "create_playlist"):
            with connect() as conn:
                conn.execute(
                    "UPDATE youtube_playlists SET status='failed',error=?,updated_at=datetime('now') WHERE id=?",
                    ("YouTube publisher is not configured; complete OAuth before retrying", playlist_id),
                )
            exc = RuntimeError("YouTube publisher is not configured")
            exc.retryable = False
            raise exc

        if playlist["status"] in {"creation_unknown", "creating"} and not playlist["youtube_playlist_id"]:
            with connect() as conn:
                conn.execute(
                    """UPDATE youtube_playlists SET status='creation_unknown',error=?,updated_at=datetime('now')
                       WHERE id=? AND youtube_playlist_id IS NULL AND status IN ('creating','creation_unknown')""",
                    ("Playlist creation may have reached YouTube; verify it in YouTube Studio and reconcile before retrying", playlist_id),
                )
            exc = RuntimeError("Playlist creation outcome is uncertain; reconcile it in YouTube Studio before retrying")
            exc.retryable = False
            raise exc

        content_ids = json.loads(playlist["content_ids_json"] or "[]")
        # Validate the complete playlist before creating the remote resource. A
        # release removed/unpublished after the API request must not leave an
        # empty or incomplete playlist on the channel.
        for content_id in content_ids:
            with connect() as conn:
                published_item = conn.execute(
                    """SELECT external_id,status FROM publications
                       WHERE content_item_id=? AND platform='youtube'""",
                    (content_id,),
                ).fetchone()
            if not published_item or published_item["status"] != "published" or not published_item["external_id"]:
                with connect() as conn:
                    conn.execute(
                        "UPDATE youtube_playlists SET status='failed',error=?,updated_at=datetime('now') WHERE id=?",
                        (f"Content item {content_id} is no longer published on YouTube", playlist_id),
                    )
                exc = RuntimeError(f"Content item {content_id} is not published on YouTube")
                exc.retryable = False
                raise exc
        youtube_playlist_id = playlist["youtube_playlist_id"]
        if not youtube_playlist_id:
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute(
                    """UPDATE youtube_playlists SET status='creating',error=NULL,updated_at=datetime('now')
                       WHERE id=? AND youtube_playlist_id IS NULL AND status IN ('queued','retrying')""",
                    (playlist_id,),
                )
                if cur.rowcount != 1:
                    conn.execute("ROLLBACK")
                    exc = RuntimeError("Playlist creation is already in progress or requires reconciliation")
                    exc.retryable = False
                    raise exc
                conn.execute("COMMIT")
            try:
                youtube_playlist_id = await self.publisher.create_playlist(
                    playlist["title"], playlist["description"], playlist["privacy_status"]
                )
            except Exception as exc:
                if getattr(exc, "outcome_unknown", False):
                    status = "creation_unknown"
                    exc.retryable = False
                elif getattr(exc, "retryable", True):
                    attempts = int(job.get("attempts", 1))
                    max_attempts = int(job.get("max_attempts", 3))
                    status = "retrying" if attempts < max_attempts else "failed"
                    if attempts >= max_attempts:
                        exc.retryable = False
                else:
                    status = "failed"
                with connect() as conn:
                    conn.execute(
                        "UPDATE youtube_playlists SET status=?,error=?,updated_at=datetime('now') WHERE id=? AND youtube_playlist_id IS NULL",
                        (status, str(exc), playlist_id),
                    )
                raise
            with connect() as conn:
                conn.execute(
                    """UPDATE youtube_playlists SET youtube_playlist_id=?,status='adding_items',
                       error=NULL,updated_at=datetime('now') WHERE id=? AND youtube_playlist_id IS NULL""",
                    (youtube_playlist_id, playlist_id),
                )
                current = conn.execute(
                    "SELECT youtube_playlist_id FROM youtube_playlists WHERE id=?", (playlist_id,)
                ).fetchone()
                youtube_playlist_id = current["youtube_playlist_id"]

        for position, content_id in enumerate(content_ids):
            with connect() as conn:
                item = conn.execute(
                    """SELECT p.external_id,p.status FROM publications p
                       WHERE p.content_item_id=? AND p.platform='youtube'""",
                    (content_id,),
                ).fetchone()
                existing = conn.execute(
                    "SELECT status FROM youtube_playlist_items WHERE playlist_id=? AND content_item_id=?",
                    (playlist_id, content_id),
                ).fetchone()
            if not item or item["status"] != "published" or not item["external_id"]:
                with connect() as conn:
                    conn.execute(
                        "UPDATE youtube_playlists SET status='failed',error=?,updated_at=datetime('now') WHERE id=?",
                        (f"Content item {content_id} is no longer published on YouTube", playlist_id),
                    )
                exc = RuntimeError(f"Content item {content_id} is not published on YouTube")
                exc.retryable = False
                raise exc
            if existing and existing["status"] == "added":
                continue
            try:
                await self.publisher.add_video_to_playlist(youtube_playlist_id, item["external_id"], position)
            except Exception as exc:
                with connect() as conn:
                    conn.execute(
                        "UPDATE youtube_playlists SET status='partial',error=?,updated_at=datetime('now') WHERE id=?",
                        (str(exc), playlist_id),
                    )
                raise
            import uuid
            now = datetime.now(timezone.utc).isoformat()
            with connect() as conn:
                conn.execute(
                    """INSERT INTO youtube_playlist_items
                       (id,playlist_id,content_item_id,youtube_video_id,position,status,created_at,updated_at)
                       VALUES(?,?,?,?,?,'added',?,?)
                       ON CONFLICT(playlist_id,content_item_id) DO UPDATE SET
                       youtube_video_id=excluded.youtube_video_id,position=excluded.position,
                       status='added',error=NULL,updated_at=excluded.updated_at""",
                    (str(uuid.uuid4()), playlist_id, content_id, item["external_id"], position, now, now),
                )
        with connect() as conn:
            conn.execute(
                "UPDATE youtube_playlists SET status='published',error=NULL,updated_at=datetime('now') WHERE id=?",
                (playlist_id,),
            )
        return {"playlist_id": playlist_id, "youtube_playlist_id": youtube_playlist_id, "status": "published", "item_count": len(content_ids)}

    async def publish_youtube(self, job):
        if self.publisher is None:
            raise RuntimeError("YouTube publisher is not configured")
        content_id = job["payload"]["content_id"]
        publication = self.publications.claim(content_id, "youtube")
        if publication.get("status") == "published":
            return publication
        if not publication.get("_claimed_new", False):
            exc = RuntimeError(
                "A prior YouTube upload is still marked publishing. Refusing to upload again; "
                "reconcile the existing YouTube video/publication record before retrying."
            )
            exc.retryable = False
            raise exc
        with connect() as conn:
            item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
        meta = json.loads(item["metadata_json"] or "{}") if item else {}
        if not item:
            raise KeyError(content_id)
        episode_meta = meta.get("episode") if isinstance(meta.get("episode"), dict) else {}
        thumbnail_meta = meta.get("thumbnail") if isinstance(meta.get("thumbnail"), dict) else {}
        item_type = str(item["type"])
        medium = meta.get("medium") or (
            "music" if item_type == "music_longform" else
            "manga" if item_type == "chapter_summary" else "anime"
        )
        metadata = build_video_metadata(
            title=meta.get("youtube_title") or item["title"],
            fallback_title=item["title"],
            hook=meta.get("script_hook") or episode_meta.get("hook") or meta.get("hook", ""),
            summary=meta.get("description") or episode_meta.get("logline") or meta.get("script_outro") or "",
            series=meta.get("series_title") or meta.get("series") or meta.get("anime") or "",
            medium=medium,
            angle=meta.get("script_angle") or meta.get("content_angle") or episode_meta.get("theme") or "",
            tags=meta.get("tags") or [],
            privacy=meta.get("privacy_status", meta.get("privacy", "private")),
            category_id=str(meta.get("category_id", "24")),
            made_for_kids=(meta.get("audience_classification") == "made_for_kids"),
            contains_synthetic_media=bool(meta.get("ai_disclosure_required") and meta.get("ai_disclosed")),
            is_short=("short" in item_type or "summary" in item_type or "big_moment" in item_type),
            thumbnail_path=thumbnail_meta.get("youtube_thumbnail_path") or meta.get("thumbnail_path"),
        )
        gate = self.publish_gate.check(content_id, job["payload"]["video_path"])
        if not gate["ok"]:
            self.publications.fail(publication["id"], "; ".join(gate["errors"]))
            exc = RuntimeError("Publication gate failed: " + "; ".join(gate["errors"]))
            exc.retryable = False
            raise exc
        try:
            result = await self.publisher.publish(job["payload"]["video_path"], metadata)
        except Exception as exc:
            # A transport failure after YouTube may have accepted bytes is not
            # a definitive failure. Keep the publication claim locked so a
            # retry cannot create a duplicate video.
            if getattr(exc, "outcome_unknown", False):
                self.publications.mark_unknown(publication["id"], exc)
            else:
                self.publications.fail(publication["id"], exc)
            raise
        self.publications.complete(publication["id"], result)
        with connect() as conn:
            conn.execute("UPDATE content_items SET status='published',updated_at=datetime('now') WHERE id=?", (content_id,))
        return result

