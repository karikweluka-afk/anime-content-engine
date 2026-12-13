from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import pytest
from app.production.longform import LongformEngine


class FakeImageRouter:
    async def execute(self, capability, payload, commercial_only=True):
        image = Image.new("RGB", (1920, 1080), (20, 15, 35))
        image.save(payload["output_path"], format="PNG")
        return "procedural-art", SimpleNamespace(metadata={"generation_method": "procedural"})


class FakeAssets:
    def __init__(self):
        self.registered = []
    def register(self, asset_type, path, *, license_status, metadata):
        self.registered.append((asset_type, Path(path), license_status, metadata))
        return f"asset-{len(self.registered)}"


@pytest.mark.asyncio
async def test_longform_cover_derivative_is_separate_from_single_video_background(tmp_path):
    assets = FakeAssets()
    engine = LongformEngine(FakeImageRouter(), work_dir=tmp_path, assets=assets)
    result = await engine.create_thumbnail(
        "music-item", prompt="original symbolic dark fantasy art",
        title="A Long Dark Anime Music Title That Must Fit Inside The Thumbnail Without Cropping",
        subtitle="Ruin",
    )
    background = Path(result["path"])
    cover = Path(result["youtube_thumbnail_path"])
    assert background.is_file()
    assert cover.is_file()
    with Image.open(background) as original:
        assert original.size == (1920, 1080)
    with Image.open(cover) as thumbnail:
        assert thumbnail.size == (1280, 720)
        assert thumbnail.format == "JPEG"
    assert cover != background
    assert len(assets.registered) == 2
    assert assets.registered[0][0] == "image"
    assert assets.registered[0][3]["asset_role"] == "music_video_background"
    assert assets.registered[1][0] == "thumbnail"
    assert assets.registered[1][3]["asset_role"] == "youtube_thumbnail"
    assert all(item[3]["rights_cleared"] for item in assets.registered)
