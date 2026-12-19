import json
from datetime import datetime, timezone
from pathlib import Path

from app.database import database
from app.production.assets import AssetStore
from app.production.captions import make_caption_segments
from app.production.manifest import ProductionManifest
from app.production.qa import validate_short
from app.production.render import FFmpegRenderer
from app.production.state import ProductionState
from app.production.subtitles import make_srt, timed_segments
from app.production.visuals import build_visual_plan
from app.production.orchestrator import ProductionOrchestrator
from app.queue.queue import JobQueue
from app.production.render_job import stage_render_inputs, render_output_path, sha256_file


def _scene_prompt_for_shot(scene_prompts, shot_index, shot_count):
    """Map each planned render shot to one episode-specific scene prompt."""
    if not scene_prompts:
        return ""
    if shot_count <= 0 or shot_index < 0 or shot_index >= shot_count:
        raise ValueError("Invalid visual shot index/count")
    selected = min(len(scene_prompts) - 1, (shot_index * len(scene_prompts)) // shot_count)
    return str(scene_prompts[selected]).strip()


class ProductionEngine:
    """Deterministic short-production coordinator.

    Expensive generation is delegated to the shared provider router. File
    creation, timing, rendering, persistence and QA remain deterministic.
    """
    def __init__(self, router, *, work_dir="data/production", renderer=None, assets=None, animation_renderer=None):
        self.router = router
        self.work_dir = Path(work_dir).resolve()
        self.renderer = renderer or FFmpegRenderer()
        self.animation_renderer = animation_renderer
        self.assets = assets or AssetStore()
        self.orchestrator = ProductionOrchestrator(router, self.assets, self.work_dir)
        self.queue = JobQueue()
        self.artifact_root = Path(__import__("os").getenv("ACE_ARTIFACT_INBOX", "data/worker_artifacts")).resolve()

    def _save_manifest(self, manifest: ProductionManifest):
        now = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(manifest.to_dict(), sort_keys=True)
        with database.connect() as conn:
            conn.execute("""INSERT INTO production_manifests(content_id,manifest_json,updated_at)
                VALUES (?,?,?)
                ON CONFLICT(content_id) DO UPDATE SET manifest_json=excluded.manifest_json,
                updated_at=excluded.updated_at""", (manifest.content_id, payload, now))

    def load_manifest(self, content_id):
        with database.connect() as conn:
            row = conn.execute("SELECT manifest_json FROM production_manifests WHERE content_id=?", (content_id,)).fetchone()
        if not row:
            return None
        return json.loads(row["manifest_json"])

    def finalize_render(self, *, content_id, render_job_id, render_result):
        """Verify a completed remote render before registering or admitting it."""
        job = self.queue.get(render_job_id)
        if not job or job.get("type") not in {"render_short", "render_animation"} or job.get("status") != "completed":
            raise RuntimeError("Render job is missing, incomplete, or has the wrong type")
        payload = job.get("payload") or {}
        if str(payload.get("content_id")) != str(content_id):
            raise RuntimeError("Render job belongs to a different content item")
        if job["type"] == "render_short":
            from app.production.render_job import RenderJobContract
            contract = RenderJobContract.from_payload(payload.get("render_contract"))
        else:
            from app.production.animation_job import AnimationJobContract
            contract = AnimationJobContract.from_payload(payload.get("animation_contract"))
        if contract.content_id != str(content_id):
            raise RuntimeError("Render contract belongs to a different content item")
        if not isinstance(render_result, dict):
            raise ValueError("Render completion result is missing")
        if render_result.get("artifact") != contract.output_name:
            raise RuntimeError("Render output name does not match the immutable contract")
        output = render_output_path(
            self.artifact_root,
            content_id,
            render_job_id,
            contract.output_name,
        )
        if not output.is_file():
            raise FileNotFoundError("Completed render artifact is missing from controller storage")
        digest = sha256_file(output)
        if digest != render_result.get("output_sha256"):
            raise RuntimeError("Controller render artifact checksum does not match worker result")
        if int(render_result.get("size_bytes", -1)) != output.stat().st_size:
            raise RuntimeError("Controller render artifact size does not match worker result")

        import subprocess
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(output)],
            check=True, capture_output=True, text=True,
        )
        actual_duration = float(probe.stdout.strip())
        manifest_data = self.load_manifest(content_id)
        if not manifest_data:
            raise RuntimeError("Production manifest is missing for completed render")
        manifest = ProductionManifest(**manifest_data)
        if manifest.state not in {ProductionState.RENDERING.value, ProductionState.RENDERED.value}:
            raise RuntimeError("Production manifest is not eligible for remote render finalization")
        if manifest.state == ProductionState.RENDERED.value and manifest.video_path:
            if Path(manifest.video_path).resolve() != output.resolve():
                raise RuntimeError("Previously finalized manifest points to a different render artifact")
        qa = validate_short(
            script=manifest.narration,
            audio_path=manifest.audio_path,
            video_path=str(output),
            duration=actual_duration,
            min_seconds=max(1, contract.target_seconds - 2),
            max_seconds=contract.target_seconds + 2,
        )
        manifest.video_path = str(output)
        manifest.qa = qa | {"actual_duration": actual_duration, "sha256": digest}
        manifest.state = ProductionState.RENDERED.value if qa["ok"] else ProductionState.FAILED.value
        manifest.metadata.update({
            "render_job_id": render_job_id,
            "render_output_sha256": digest,
            "render_worker_result": render_result,
        })
        self._save_manifest(manifest)

        # The render proves media integrity, not commercial rights or platform
        # compliance. Those remain explicitly unverified until automated
        # evidence-producing checks pass.
        audio_provider_id = manifest.metadata.get("audio_provider_id", "unknown")
        visual_provider_ids = list(manifest.metadata.get("visual_provider_ids") or [])
        third_party_content = (
            audio_provider_id != "espeak-local"
            or any(provider_id != "procedural-art" for provider_id in visual_provider_ids)
        )
        if job["type"] == "render_animation":
            animation_contract = payload.get("animation_contract") or {}
            scene_manifest = (
                self.artifact_root / str(content_id) / "inputs" /
                str(animation_contract.get("scenes_name", ""))
            )
            if not scene_manifest.is_file():
                raise FileNotFoundError("Verified animation scene manifest is missing")
            self.assets.register(
                "animation_manifest", scene_manifest,
                license_status="commercial_ok",
                metadata={
                    "content_id": content_id, "animation_mode": "rigged_2d",
                    "third_party_content": False, "third_party_rights_cleared": True,
                    "rights_cleared": True,
                    "rights_basis": "original_local_animation_scene_data",
                },
            )
        rights_cleared = not third_party_content
        self.assets.register(
            "video", output,
            license_status="commercial_ok" if rights_cleared else "requires_review",
            metadata={
                "content_id": content_id,
                "render_job_id": render_job_id,
                "sha256": digest,
                "rights_cleared": rights_cleared,
                "third_party_content": third_party_content,
                "third_party_rights_cleared": rights_cleared,
                "rights_basis": "original_local_assets" if rights_cleared else "provider_rights_not_independently_verified",
            },
        )
        with database.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM content_items WHERE id=?", (content_id,)
            ).fetchone()
            meta = json.loads(row["metadata_json"] or "{}") if row else {}
            meta.setdefault("copyright_status", "unverified")
            meta.setdefault("copyright_scan_status", "pending")
            meta.setdefault("policy_status", "pending")
            meta.setdefault("audience_classification", "unknown")
            meta.setdefault("audience_classification_status", "pending")
            meta.setdefault("safety_scan_status", "pending")
            meta["ai_generated_media"] = manifest.metadata.get("ai_generated_media") is True
            meta["ai_disclosure_required"] = manifest.metadata.get("ai_generated_media") is True
            meta.setdefault("ai_disclosure_status", "pending")
            meta["contains_synthetic_media"] = True
            meta["third_party_content"] = third_party_content
            meta["third_party_rights_cleared"] = rights_cleared
            meta["human_review_required"] = False
            meta["render_integrity"] = {"sha256": digest, "size_bytes": output.stat().st_size}
            conn.execute(
                "UPDATE content_items SET status=?,metadata_json=?,updated_at=datetime('now') WHERE id=?",
                ("ready_to_publish" if qa["ok"] else "failed", json.dumps(meta, sort_keys=True), content_id),
            )
        if not qa["ok"]:
            raise RuntimeError("Final media QA failed: " + "; ".join(qa["errors"]))

        # Animated series continuity advances only after the remote artifact
        # has passed controller-side checksum, FFprobe, and media QA.
        with database.connect() as conn:
            item_type_row = conn.execute(
                "SELECT type FROM content_items WHERE id=?", (content_id,)
            ).fetchone()
        if item_type_row and item_type_row["type"] == "animated_comedy_short":
            episode = meta.get("episode")
            episode_number = int(meta.get("episode_number", 0) or 0)
            if isinstance(episode, dict) and episode_number > 0:
                from app.animation.comedy_series import load_story
                from app.animation.episode_store import save_story_continuity
                story = load_story()
                current_number = int((story.get("continuity") or {}).get("episode_number", 0))
                if episode_number == current_number + 1:
                    save_story_continuity(story, episode, episode_number)
                elif episode_number > current_number + 1:
                    raise RuntimeError("Animation continuity has a gap; refusing to skip missing episodes")
        return manifest.to_dict()

    async def produce_short(self, content_id, narration, *, target_seconds=50, voice="default", visual_prompt=None, visual_prompts=None, motion=False, animation_scenes=None):
        out_dir = self.orchestrator._safe_content_dir(content_id)
        now = datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            conn.execute("""INSERT OR IGNORE INTO content_items
                (id,type,status,title,created_at,updated_at) VALUES (?,?,?,?,?,?)""",
                (content_id, "short", ProductionState.ASSETS_QUEUED.value, content_id, now, now))
        manifest = ProductionManifest(content_id=content_id, state=ProductionState.ASSETS_QUEUED.value, narration=narration)
        self._save_manifest(manifest)

        captions = make_caption_segments(narration)
        duration = float(target_seconds)
        timed = timed_segments(captions, duration)
        subtitle_path = out_dir / "captions.srt"
        subtitle_path.write_text(make_srt(timed), encoding="utf-8")
        manifest.subtitle_path = str(subtitle_path)

        audio = await self.orchestrator.synthesize_script(content_id, narration, voice=voice, duration_seconds=target_seconds)
        manifest.audio_path = audio["path"]

        visual_plan = build_visual_plan(narration, target_seconds)
        visual_paths = []
        visual_provider_ids = []
        image_cache = {}
        video_path = out_dir / "final.mp4"

        if animation_scenes is not None:
            if not isinstance(animation_scenes, (list, tuple)) or not animation_scenes:
                raise ValueError("animation_scenes must be a non-empty scene list")
            if len(animation_scenes) > 12:
                raise ValueError("Animated short exceeds the 12-scene production limit")
            from app.production.animation_job import stage_animation_render_inputs
            animation_manifest_path = out_dir / "animation-scenes.json"
            animation_manifest_path.write_text(
                json.dumps(animation_scenes, ensure_ascii=False, sort_keys=True, indent=2),
                encoding="utf-8",
            )
            contract, staged_inputs = stage_animation_render_inputs(
                content_id, manifest.audio_path, animation_scenes,
                root=self.artifact_root, target_seconds=int(target_seconds),
                width=720, height=1280, fps=24, subtitle_path=subtitle_path,
            )
            audio_provider_id = audio.get("provider_id", "unknown")
            manifest.visual_paths = []
            manifest.metadata.update({
                "animation_mode": "rigged_2d",
                "character_animation": True,
                "render_mode": "rigged_2d",
                "animation_contract": contract.to_payload(),
                "render_inputs_dir": str(staged_inputs),
                "audio_provider_id": audio_provider_id,
                "visual_provider_ids": [],
                "ai_generated_media": True,
                "script_generated_by_ai": True,
            })
            manifest.state = ProductionState.RENDERING.value
            self._save_manifest(manifest)
            self.assets.register(
                "animation_manifest", animation_manifest_path,
                license_status="commercial_ok",
                metadata={
                    "content_id": content_id, "animation_mode": "rigged_2d",
                    "third_party_content": False, "third_party_rights_cleared": True,
                    "rights_cleared": True,
                    "rights_basis": "original_local_animation_scene_data",
                },
            )
            render_job_id = self.queue.enqueue(
                "render_animation",
                {"content_id": content_id, "animation_contract": contract.to_payload()},
                priority=75,
                idempotency_key=(
                    "render-animation:" + content_id + ":" +
                    __import__("hashlib").sha256(
                        json.dumps(contract.to_payload(), sort_keys=True).encode("utf-8")
                    ).hexdigest()
                ),
                compute_class="heavy",
            )
            with database.connect() as conn:
                conn.execute(
                    "UPDATE content_items SET status=?,updated_at=datetime('now') WHERE id=?",
                    (ProductionState.RENDERING.value, content_id),
                )
            return {
                "content_id": content_id,
                "state": ProductionState.RENDERING.value,
                "render_job_id": render_job_id,
                "animation_contract": contract.to_payload(),
                "status": "animation_render_queued",
                "audio_path": manifest.audio_path,
                "subtitle_path": str(subtitle_path),
                "visual_paths": [],
                "animation_manifest_path": str(animation_manifest_path),
                "media_provenance": {
                    "animation_mode": "rigged_2d",
                    "character_animation": True,
                    "visual_shot_count": 0,
                    "unique_visual_generations": 0,
                    "duplicate_visuals_reused": 0,
                    "ai_generated_media": True,
                    "third_party_content": audio.get("provider_id", "unknown") != "espeak-local",
                },
            }
        else:
            if visual_prompts is not None:
                if not isinstance(visual_prompts, (list, tuple)) or not visual_prompts:
                    raise ValueError("visual_prompts must be a non-empty list when provided")
                if any(not str(item).strip() for item in visual_prompts):
                    raise ValueError("Every supplied scene prompt must be non-empty")
                for shot in visual_plan:
                    scene_prompt = _scene_prompt_for_shot(visual_prompts, shot.index, len(visual_plan))
                    shot.prompt = f"{visual_prompt}. Scene: {scene_prompt}" if visual_prompt else scene_prompt
            elif visual_prompt:
                for shot in visual_plan:
                    shot.prompt = f"{visual_prompt}. Scene: {shot.caption}"
            if not visual_plan:
                raise RuntimeError("No visual shots could be planned for this short")
            for shot in visual_plan:
                cache_key = shot.prompt.strip()
                if cache_key in image_cache:
                    cached_path, provider_id = image_cache[cache_key]
                    visual_paths.append(cached_path)
                    visual_provider_ids.append(provider_id)
                    continue
                visual_path = out_dir / f"visual-{shot.index:02d}.png"
                provider_id, _ = await self.router.execute(
                    "image_generation",
                    {"prompt": shot.prompt, "output_path": str(visual_path),
                     "content_id": content_id, "width": 1080, "height": 1920},
                    commercial_only=True,
                )
                if not visual_path.is_file() or visual_path.stat().st_size < 100:
                    raise RuntimeError(f"Image provider returned an invalid scene image: {shot.index}")
                local_art = provider_id == "procedural-art"
                self.assets.register(
                    "image", visual_path,
                    license_status="commercial_ok" if local_art else "requires_review",
                    metadata={"provider_id": provider_id, "content_id": content_id,
                              "shot_index": shot.index, "rights_cleared": local_art,
                              "rights_basis": "provider_license_review_required" if provider_id != "procedural-art" else "original_local_procedural_art",
                              "third_party_content": provider_id != "procedural-art",
                              "third_party_rights_cleared": local_art,
                              "ai_generated": provider_id != "procedural-art",
                              "generation_method": "procedural" if provider_id == "procedural-art" else "hosted_image_model",
                              "ai_realistic": False},
                )
                image_cache[cache_key] = (str(visual_path), provider_id)
                visual_paths.append(str(visual_path))
                visual_provider_ids.append(provider_id)
            manifest.visual_paths = visual_paths
            manifest.state = ProductionState.ASSETS_READY.value
            self._save_manifest(manifest)
            manifest.state = ProductionState.RENDERING.value
            self._save_manifest(manifest)
            render_options = {
                "audio": manifest.audio_path, "visuals": visual_paths, "output": video_path,
                "visual_durations": [shot.duration for shot in visual_plan],
                "subtitle_path": subtitle_path,
            }
            if motion:
                render_options["motion"] = True

            # Oracle is the control plane: stage immutable inputs and enqueue
            # the heavy render for a separately registered worker.
            contract, staged_inputs = stage_render_inputs(
                content_id, manifest.audio_path, visual_paths,
                root=self.artifact_root, target_seconds=int(target_seconds),
                width=1080, height=1920, fps=30,
                subtitle_path=subtitle_path,
                visual_durations=[shot.duration for shot in visual_plan],
                motion=bool(motion),
            )
            manifest.metadata.update({
                "render_mode": "still_art_motion",
                "render_contract": contract.to_payload(),
                "render_inputs_dir": str(staged_inputs),
                "audio_provider_id": audio.get("provider_id", "unknown"),
                "visual_provider_ids": sorted(set(visual_provider_ids)),
                "ai_generated_media": True,
                "script_generated_by_ai": True,
            })
            manifest.state = ProductionState.RENDERING.value
            self._save_manifest(manifest)
            render_job_id = self.queue.enqueue(
                "render_short",
                {"content_id": content_id, "render_contract": contract.to_payload()},
                priority=70,
                idempotency_key=(
                    "render-short:" + content_id + ":" + __import__("hashlib").sha256(
                        json.dumps(contract.to_payload(), sort_keys=True).encode("utf-8")
                    ).hexdigest()
                ),
                compute_class="heavy",
            )
            with database.connect() as conn:
                conn.execute(
                    "UPDATE content_items SET status=?,updated_at=datetime('now') WHERE id=?",
                    (ProductionState.RENDERING.value, content_id),
                )
            unique_visuals = len(set(visual_paths))
            return {
                "content_id": content_id,
                "state": ProductionState.RENDERING.value,
                "render_job_id": render_job_id,
                "render_contract": contract.to_payload(),
                "status": "render_queued",
                "audio_path": manifest.audio_path,
                "subtitle_path": str(subtitle_path),
                "visual_paths": visual_paths,
                "media_provenance": {
                    "animation_mode": "still_art_motion",
                    "character_animation": False,
                    "visual_shot_count": len(visual_paths),
                    "unique_visual_generations": unique_visuals,
                    "duplicate_visuals_reused": len(visual_paths) - unique_visuals,
                    "ai_generated_media": True,
                    "third_party_content": (
                        audio.get("provider_id", "unknown") != "espeak-local"
                        or any(item != "procedural-art" for item in visual_provider_ids)
                    ),
                },
            }

        manifest.video_path = str(video_path)
        manifest.state = ProductionState.RENDERED.value
        self._save_manifest(manifest)

        # Validate against the actual media duration, not the requested duration.
        import subprocess
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
                               check=True, capture_output=True, text=True)
        actual_duration = float(probe.stdout.strip())
        qa = validate_short(script=narration, audio_path=manifest.audio_path,
                            video_path=manifest.video_path, duration=actual_duration,
                            min_seconds=max(1, target_seconds - 2), max_seconds=target_seconds + 2)
        manifest.qa = qa | {"actual_duration": actual_duration}
        audio_provider_id = audio.get("provider_id", "unknown")
        hosted_audio = audio_provider_id != "espeak-local"
        hosted_visuals = any(provider_id != "procedural-art" for provider_id in visual_provider_ids)
        rights_cleared = not hosted_audio and not hosted_visuals
        self.assets.register(
            "video", video_path,
            license_status="commercial_ok" if rights_cleared else "requires_review",
            metadata={
                "content_id": content_id,
                "animation_mode": "rigged_2d" if animation_scenes is not None else "still_art_motion",
                "character_animation": animation_scenes is not None,
                "audio_provider_id": audio_provider_id,
                "visual_provider_ids": sorted(set(visual_provider_ids)),
                "third_party_content": not rights_cleared,
                "rights_cleared": rights_cleared,
            },
        )
        with database.connect() as conn:
            row = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
            meta = json.loads(row["metadata_json"] or "{}") if row else {}
            audio_provider_id = audio.get("provider_id", "unknown")
            hosted_audio = audio_provider_id != "espeak-local"
            hosted_visuals = any(provider_id != "procedural-art" for provider_id in visual_provider_ids)
            media_provenance = {
                "audio_provider_id": audio_provider_id,
                "visual_provider_ids": sorted(set(visual_provider_ids)),
                "unique_visual_generations": len(image_cache),
                "visual_shot_count": len(visual_plan) if animation_scenes is None else 0,
                "duplicate_visuals_reused": len(visual_plan) - len(image_cache) if animation_scenes is None else 0,
                "animation_mode": "rigged_2d" if animation_scenes is not None else "still_art_motion",
                "character_animation": animation_scenes is not None,
                "ai_generated_media": hosted_audio or hosted_visuals or animation_scenes is not None,
                "script_generated_by_ai": animation_scenes is not None,
                "third_party_content": hosted_audio or hosted_visuals,
            }
            meta.update({"narration": narration, "copyright_status": "unverified", "copyright_scan_status": "requires_review", "third_party_content": media_provenance["third_party_content"], "third_party_rights_cleared": not media_provenance["third_party_content"], "media_provenance": media_provenance, "policy_status": "requires_review", "audience_classification": "not_made_for_kids", "spam_risk": False, "deceptive_risk": False, "human_review_required": True, "ai_disclosure_required": media_provenance["ai_generated_media"]})
            conn.execute("UPDATE content_items SET metadata_json=? WHERE id=?", (json.dumps(meta, sort_keys=True), content_id))
        manifest.state = ProductionState.READY_TO_PUBLISH.value if qa["ok"] else ProductionState.FAILED.value
        self._save_manifest(manifest)
        if not qa["ok"]:
            raise RuntimeError("Final QA failed: " + "; ".join(qa["errors"]))
        result = manifest.to_dict()
        result["media_provenance"] = media_provenance
        return result
