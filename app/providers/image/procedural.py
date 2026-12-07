"""Deterministic, locally rendered anime-inspired editorial backgrounds.

This is a no-quota fallback, not a diffusion model. It creates original abstract
visuals and deliberately avoids depicting named copyrighted characters or scenes.
"""
from __future__ import annotations

import hashlib
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app.providers.base import ProviderAdapter, ProviderResult


class ProceduralImageAdapter(ProviderAdapter):
    def __init__(self, provider_id="procedural-image"):
        self.provider_id = provider_id

    async def execute(self, capability, payload):
        if capability != "image_generation":
            raise ValueError(f"Unsupported capability: {capability}")

        output = Path(payload["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        width = max(256, min(2048, int(payload.get("width", 1080))))
        height = max(256, min(2048, int(payload.get("height", 1920))))
        seed_text = str(payload.get("prompt", "original cinematic background"))
        seed = int.from_bytes(hashlib.sha256(seed_text.encode("utf-8")).digest()[:8], "big")
        rng = random.Random(seed)

        palettes = [
            ((5, 8, 18), (21, 13, 38), (112, 44, 166)),
            ((7, 10, 16), (18, 26, 43), (30, 143, 178)),
            ((13, 7, 12), (39, 13, 25), (190, 47, 68)),
            ((5, 10, 12), (13, 32, 35), (35, 150, 119)),
            ((10, 8, 20), (34, 20, 55), (190, 130, 54)),
        ]
        top, bottom, accent = palettes[seed % len(palettes)]

        image = Image.new("RGB", (width, height))
        draw = ImageDraw.Draw(image)
        for y in range(height):
            t = y / max(1, height - 1)
            color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
            draw.line((0, y, width, y), fill=color)

        glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        glow_draw = ImageDraw.Draw(glow)
        cx = rng.randint(width // 4, width * 3 // 4)
        cy = rng.randint(height // 5, height * 4 // 5)
        radius = int(min(width, height) * rng.uniform(0.22, 0.42))
        glow_draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(*accent, 115),
        )
        glow = glow.filter(ImageFilter.GaussianBlur(max(20, radius // 2)))
        image = Image.alpha_composite(image.convert("RGBA"), glow)

        geometry = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        g = ImageDraw.Draw(geometry)
        for _ in range(18):
            x1 = rng.randint(-width // 2, width)
            y1 = rng.randint(0, height)
            x2 = x1 + rng.randint(width // 5, width)
            y2 = y1 - rng.randint(height // 5, height // 2)
            alpha = rng.randint(12, 42)
            g.line((x1, y1, x2, y2), fill=(*accent, alpha), width=rng.randint(1, 5))

        for _ in range(5):
            x = rng.randint(-width // 4, width)
            y = rng.randint(0, height)
            r = rng.randint(max(18, width // 30), max(30, width // 9))
            g.ellipse((x - r, y - r, x + r, y + r),
                      outline=(*accent, rng.randint(20, 65)), width=rng.randint(1, 4))

        # Manga-like halftone texture, kept subtle so captions remain readable.
        spacing = max(12, width // 70)
        for y in range(height // 2, height, spacing):
            for x in range(width // 2, width, spacing):
                distance = ((x - width * 0.78) ** 2 + (y - height * 0.82) ** 2) ** 0.5
                alpha = max(0, int(24 - distance / max(width, height) * 18))
                if alpha:
                    g.ellipse((x, y, x + 2, y + 2), fill=(220, 220, 240, alpha))

        geometry = geometry.filter(ImageFilter.GaussianBlur(1.2))
        image = Image.alpha_composite(image, geometry)

        noise = Image.effect_noise((width, height), 12).convert("L")
        grain = Image.new("RGBA", (width, height), (220, 225, 240, 0))
        grain.putalpha(noise.point(lambda value: int(value * 0.10)))
        image = Image.alpha_composite(image, grain)
        image.convert("RGB").save(output, format="PNG", optimize=True)

        return ProviderResult(
            output=str(output),
            usage=0,
            metadata={
                "rendered_locally": True,
                "visual_style": "original_abstract_manga_editorial",
                "third_party_content": False,
                "rights_cleared": True,
            },
        )
