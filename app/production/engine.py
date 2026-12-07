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


class ProductionEngine:
    """Deterministic short-production coordinator.

    Expensive generation is delegated to the shared provider router. File
    creation, timing, rendering, persistence and QA remain deterministic.
    """
    def __init__(self, router, *, work_dir="data/production", renderer=None, assets=None):
        self.router = router
        self.work_dir = Path(work_dir).resolve()
        self.renderer = renderer or FFmpegRenderer()
        self.assets = assets or AssetStore()
        self.orchestrator = ProductionOrchestrator(router, self.assets, self.work_dir)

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

    async def produce_short(self, content_id, narration, *, target_seconds=50, voice="default", visual_prompt=None):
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
        if visual_prompt:
            # Preserve a caller-supplied art direction while still giving each
            # scene a distinct visual prompt derived from its narration segment.
            for shot in visual_plan:
                shot.prompt = f"{visual_prompt}. Scene: {shot.caption}"
        if not visual_plan:
            raise RuntimeError("No visual shots could be planned for this short")
        visual_paths = []
        for shot in visual_plan:
            visual_path = out_dir / f"visual-{shot.index:02d}.png"
            provider_id, _ = await self.router.execute(
                "image_generation",
                {"prompt": shot.prompt, "output_path": str(visual_path),
                 "content_id": content_id, "width": 1080, "height": 1920},
                commercial_only=True,
            )
            if not visual_path.is_file() or visual_path.stat().st_size < 100:
                raise RuntimeError(f"Image provider returned an invalid scene image: {shot.index}")
            self.assets.register(
                "image", visual_path, license_status="commercial_ok",
                metadata={"provider_id": provider_id, "content_id": content_id,
                          "shot_index": shot.index, "rights_cleared": provider_id == "procedural-art",
                          "rights_basis": "provider_license_review_required" if provider_id != "procedural-art" else "original_local_procedural_art",
                          "third_party_content": provider_id != "procedural-art",
                          "third_party_rights_cleared": provider_id == "procedural-art",
                          "ai_generated": provider_id != "procedural-art",
                          "generation_method": "procedural" if provider_id == "procedural-art" else "hosted_image_model",
                          "ai_realistic": False},
            )
            visual_paths.append(str(visual_path))
        manifest.visual_paths = visual_paths
        manifest.state = ProductionState.ASSETS_READY.value
        self._save_manifest(manifest)

        manifest.state = ProductionState.RENDERING.value
        self._save_manifest(manifest)
        video_path = out_dir / "final.mp4"
        self.renderer.render(
            audio=manifest.audio_path, visuals=visual_paths, output=video_path,
            visual_durations=[shot.duration for shot in visual_plan],
            subtitle_path=subtitle_path,
        )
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
        with database.connect() as conn:
            row = conn.execute("SELECT metadata_json FROM content_items WHERE id=?", (content_id,)).fetchone()
            meta = json.loads(row["metadata_json"] or "{}") if row else {}
            meta.update({"narration": narration, "copyright_status": "unverified", "copyright_scan_status": "requires_review", "third_party_content": True, "third_party_rights_cleared": False, "policy_status": "pass", "audience_classification": "not_made_for_kids", "spam_risk": False, "deceptive_risk": False, "human_review_required": True, "ai_disclosure_required": False})
            conn.execute("UPDATE content_items SET metadata_json=? WHERE id=?", (json.dumps(meta, sort_keys=True), content_id))
        manifest.state = ProductionState.READY_TO_PUBLISH.value if qa["ok"] else ProductionState.FAILED.value
        self._save_manifest(manifest)
        if not qa["ok"]:
            raise RuntimeError("Final QA failed: " + "; ".join(qa["errors"]))
        return manifest.to_dict()
