import asyncio
import subprocess
from pathlib import Path

from app.database import database
from app.providers.base import ProviderAdapter, ProviderResult
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.tts.mock import MockTTS
from app.providers.image.mock import MockImage
from app.production.engine import ProductionEngine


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
