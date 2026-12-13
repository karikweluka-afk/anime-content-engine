import asyncio
import json
import subprocess
from pathlib import Path

from app.database import database
from app.providers.base import ProviderAdapter, ProviderResult
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.tts.mock import MockTTS
from app.providers.image.mock import MockImage
from app.production.engine import ProductionEngine
from app.animation.rigged_2d import Rigged2DRenderer


class StaticMediaProvider(ProviderAdapter):
    def __init__(self, provider_id, output=None):
        self.provider_id = provider_id
        self.output = output

    async def execute(self, capability, payload):
        if capability == "speech_synthesis":
            return await MockTTS(self.provider_id).execute(capability, payload)
        if capability == "image_generation":
            return await MockImage(self.provider_id).execute(capability, payload)
        return ProviderResult(self.output or {}, usage=1)


def _router():
    registry = ProviderRegistry()
    registry.register("tts", "tts", "mock", ["speech_synthesis"], license_status="commercial_ok")
    registry.register("image", "image", "mock", ["image_generation"], license_status="commercial_ok")
    registry.set_capacity("tts", remaining=5, health="healthy")
    registry.set_capacity("image", remaining=5, health="healthy")
    router = ResourceRouter(registry)
    router.attach("tts", StaticMediaProvider("tts"))
    router.attach("image", StaticMediaProvider("image"))
    return router


def test_end_to_end_short_production(tmp_path):
    text = ("The chapter opens with a sudden clash that changes the plan. "
            "The main character realizes the enemy has prepared for this exact move. "
            "A second reveal raises the stakes, forcing everyone to choose between "
            "retreat and a dangerous counterattack. The final scene leaves the conflict "
            "unresolved, but it clearly establishes what the next chapter must address. " * 2)
    router = _router()
    engine = ProductionEngine(router, work_dir=tmp_path)
    result = asyncio.run(engine.produce_short("content-1", text, target_seconds=6))
    assert result["state"] == "ready_to_publish"
    assert Path(result["audio_path"]).exists()
    assert Path(result["subtitle_path"]).exists()
    assert Path(result["video_path"]).exists()
    assert result["qa"]["ok"]
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=noprint_wrappers=1:nokey=1", result["video_path"]],
                           check=True, capture_output=True, text=True)
    assert 4 <= float(probe.stdout.strip()) <= 8
    assert engine.load_manifest("content-1")["state"] == "ready_to_publish"


def test_video_asset_is_registered_and_hosted_media_remains_rights_review_required(tmp_path):
    text = "A concise event recap explains the reveal and why the final scene matters. " * 4
    result = asyncio.run(ProductionEngine(_router(), work_dir=tmp_path).produce_short(
        "rights-review-short", text, target_seconds=6
    ))
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT license_status,metadata_json,uri FROM assets WHERE asset_type='video'"
        ).fetchall()
    linked = [
        row for row in rows
        if json.loads(row["metadata_json"]).get("content_id") == "rights-review-short"
    ]
    assert len(linked) == 1
    metadata = json.loads(linked[0]["metadata_json"])
    assert linked[0]["license_status"] == "requires_review"
    assert metadata["rights_cleared"] is False
    assert Path(linked[0]["uri"]).is_file()
    assert result["state"] == "ready_to_publish"


def test_deduplicated_asset_remains_linked_to_each_content_item(tmp_path):
    from app.production.assets import AssetStore
    asset_file = tmp_path / "shared.png"
    asset_file.write_bytes(b"same-original-image-bytes")
    store = AssetStore()
    first = store.register(
        "image", asset_file, license_status="commercial_ok",
        metadata={"content_id": "content-a", "rights_cleared": True},
    )
    second = store.register(
        "image", asset_file, license_status="commercial_ok",
        metadata={"content_id": "content-b", "rights_cleared": True},
    )
    assert first == second
    with database.connect() as conn:
        row = conn.execute("SELECT metadata_json FROM assets WHERE id=?", (first,)).fetchone()
    linked = json.loads(row["metadata_json"])["content_ids"]
    assert linked == ["content-a", "content-b"]


def test_media_resource_pool_is_consumed_once_per_asset(tmp_path):
    router = _router()
    text = "A concise event recap explains the reveal and why the final scene matters. " * 4
    result = asyncio.run(ProductionEngine(router, work_dir=tmp_path).produce_short("content-2", text, target_seconds=6))
    with database.connect() as conn:
        rows = conn.execute("select provider_id, remaining from provider_capacity order by provider_id").fetchall()
    remaining = {row["provider_id"]: row["remaining"] for row in rows}
    assert remaining["image"] == 5.0 - len(result["visual_paths"])
    assert remaining["tts"] == 4.0



def test_short_uses_multiple_distinct_scene_images_when_script_allows(tmp_path):
    text = (
        "The hero enters the abandoned station and notices fresh footprints. "
        "A hidden signal activates the old security system and seals the exits. "
        "The rival appears above the platform and reveals the real objective. "
        "The hero changes tactics and escapes as the station begins to collapse."
    )
    result = asyncio.run(
        ProductionEngine(_router(), work_dir=tmp_path).produce_short(
            "multi-scene-short", text, target_seconds=20
        )
    )
    assert result["state"] == "ready_to_publish"
    assert len(result["visual_paths"]) >= 2
    assert all(Path(path).is_file() for path in result["visual_paths"])


def test_duplicate_scene_prompts_reuse_generated_art_and_record_provenance(tmp_path):
    text = (
        "Ruin enters the abandoned raid dungeon and sees the corrupted respawn sigil. "
        "The Administrator changes the quest rules and Vex blocks the exit. "
        "Ruin risks a memory shard to save Morrow before the dungeon collapses."
    )
    result = asyncio.run(
        ProductionEngine(_router(), work_dir=tmp_path).produce_short(
            "duplicate-scene-prompts", text, target_seconds=20,
            visual_prompts=["Same original grimdark scene composition"],
        )
    )
    provenance = result["media_provenance"]
    assert provenance["visual_shot_count"] >= 2
    assert provenance["unique_visual_generations"] == 1
    assert provenance["duplicate_visuals_reused"] == provenance["visual_shot_count"] - 1
    assert len(result["visual_paths"]) == provenance["visual_shot_count"]
    assert len(set(result["visual_paths"])) == 1
    assert provenance["ai_generated_media"] is True
    assert provenance["third_party_content"] is True


def test_full_2d_character_animation_bypasses_per_shot_image_generation(tmp_path):
    router = _router()
    scenes = [
        {
            "action": "Ruin casts necromancy as the paladin attacks",
            "dialogue": "Your donation is non-refundable.",
            "visual_prompt": "white gold holy knight against black violet undead",
            "animation": {
                "background": "cathedral",
                "characters": [
                    {"name": "Ruin", "action": "cast", "position": "left"},
                    {"name": "Radiant Champion", "action": "attack", "position": "right"},
                ],
                "effects": ["necromancy", "holy", "radiant"],
                "duration_seconds": 5,
            },
        }
    ]
    engine = ProductionEngine(
        router, work_dir=tmp_path,
        animation_renderer=Rigged2DRenderer(width=320, height=568, fps=6),
    )
    result = asyncio.run(engine.produce_short(
        "rigged-animation-test",
        "Ruin the undead warlord faced the white and gold Holy Order. The paladin attacked with Divine Smite. "
        "Ruin answered with necromancy and stole the enchanted sword. The Church called the theft a sacred mission.",
        target_seconds=6, animation_scenes=scenes,
    ))
    assert result["state"] == "ready_to_publish"
    assert result["media_provenance"]["animation_mode"] == "rigged_2d"
    assert result["media_provenance"]["character_animation"] is True
    assert result["media_provenance"]["visual_shot_count"] == 0
    assert result["visual_paths"] == []
    assert (tmp_path / "rigged-animation-test" / "animation-scenes.json").is_file()
    with database.connect() as conn:
        rows = conn.execute("select provider_id,remaining from provider_capacity order by provider_id").fetchall()
    remaining = {row["provider_id"]: row["remaining"] for row in rows}
    assert remaining["image"] == 5.0
