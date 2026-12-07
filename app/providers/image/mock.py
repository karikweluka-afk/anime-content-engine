from pathlib import Path

from PIL import Image, ImageDraw

from app.providers.base import ProviderAdapter, ProviderResult


class MockImage(ProviderAdapter):
    """Test image provider that creates a valid, correctly oriented raster image."""

    def __init__(self, provider_id="mock-image"):
        self.provider_id = provider_id

    async def execute(self, capability, payload):
        if capability != "image_generation":
            raise ValueError(capability)
        path = Path(payload["output_path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        requested_width = int(payload.get("width", 1080))
        requested_height = int(payload.get("height", 1920))
        scale = min(1.0, 640 / max(requested_width, requested_height))
        width = max(256, int(requested_width * scale))
        height = max(256, int(requested_height * scale))
        image = Image.new("RGB", (width, height), (16, 20, 34))
        draw = ImageDraw.Draw(image)
        draw.line((0, height, width, 0), fill=(90, 70, 130), width=max(2, width // 80))
        draw.ellipse((width // 4, height // 4, width * 3 // 4, height * 3 // 4),
                     outline=(150, 120, 190), width=max(2, width // 100))
        image.save(path, format="PNG", optimize=True)
        return ProviderResult(output={"path": str(path)}, usage=1)
