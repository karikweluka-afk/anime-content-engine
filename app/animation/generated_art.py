"""Local diffusion artwork and layered 2D composition for animation workers.

The model directory must contain a locally available Diffusers text-to-image
pipeline. Model licensing and provenance are supplied by the operator.
"""
import hashlib
import json
import os
from pathlib import Path
import random

from PIL import Image

from app.animation.gpu_2d import GPU2DRenderer
from app.animation.rigged_2d import normalize_scene


def remove_green_matte(image):
    """Remove a green backdrop while retaining dark and neutral character art."""
    image = image.convert("RGBA")
    pixels = []
    for r, g, b, a in image.getdata():
        excess = g - max(r, b)
        alpha = 0 if g > 90 and excess > 45 else a
        pixels.append((r, g, b, alpha))
    image.putdata(pixels)
    box = image.getbbox()
    if not box:
        raise ValueError("Generated character image has no foreground")
    return image.crop(box)


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class GeneratedArtRenderer(GPU2DRenderer):
    def __init__(self, *, model_path, model_revision, license_basis, **kwargs):
        super().__init__(**kwargs)
        if not model_revision or not license_basis:
            raise ValueError("Model revision and license basis are required")
        from diffusers import AutoPipelineForText2Image
        self.model_path = str(model_path)
        self.model_revision = model_revision
        self.license_basis = license_basis
        self.pipeline = AutoPipelineForText2Image.from_pretrained(
            self.model_path, torch_dtype=self.t.float16, variant=os.getenv("ACE_ANIMATION_ART_VARIANT", "fp16"), local_files_only=True
        ).to(self.device)
        self.layers = {}

    def _generate(self, prompt, seed, *, width=512, height=768):
        generator = self.t.Generator(device=self.device).manual_seed(seed)
        return self.pipeline(
            prompt, width=width, height=height, num_inference_steps=25,
            generator=generator,
        ).images[0]

    def prepare(self, scenes, directory):
        directory.mkdir(parents=True, exist_ok=True)
        records = []
        for scene in scenes:
            spec = normalize_scene(scene)
            bg = spec["background"]
            if bg not in self.layers:
                prompt = (f"Original gothic industrial dark fantasy environment, {bg}, "
                          "black iron, bone, ash, restrained crimson, cinematic 2D anime "
                          "background painting, empty scene, no people, no text")
                seed = int(hashlib.sha256(bg.encode()).hexdigest()[:8], 16)
                path = directory / f"background-{bg}.png"
                self._generate(prompt, seed).save(path)
                self.layers[bg] = Image.open(path).convert("RGBA")
                records.append({"file": path.name, "prompt": prompt, "seed": seed,
                                "sha256": file_digest(path)})
            for ch in spec["characters"]:
                key = (ch["name"], ch["action"])
                if key in self.layers:
                    continue
                prompt = (f"Original dark fantasy 2D anime character sprite, {ch['name']}, "
                          f"full body, fully enclosed helmet, {ch['action']} pose, "
                          "detailed black iron and bone or ivory armor, isolated on a "
                          "uniform bright green background, no text, no scenery")
                seed = int(hashlib.sha256(ch["name"].encode()).hexdigest()[:8], 16)
                raw = directory / f"sprite-{seed}-{ch['action']}.png"
                remove_green_matte(self._generate(prompt, seed)).save(raw)
                self.layers[key] = Image.open(raw).convert("RGBA")
                records.append({"file": raw.name, "prompt": prompt, "seed": seed,
                                "sha256": file_digest(raw)})
        manifest = {"model": self.model_path, "revision": self.model_revision,
                    "license_basis": self.license_basis, "assets": records}
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    def frame_bytes(self, scene, t):
        image = self.layers[scene["background"]].resize((self.w, self.h), Image.Resampling.LANCZOS)
        for char in scene["characters"]:
            sprite = self.layers[(char["name"], char["action"])]
            height = int(self.h * 0.54 * char["scale"])
            width = max(1, round(sprite.width * height / sprite.height))
            sprite = sprite.resize((width, height), Image.Resampling.LANCZOS)
            x = {"left": .27, "center": .5, "right": .73}[char["position"]] * self.w
            import math
            if char["action"] in {"walk", "run"}:
                x += math.sin(t * math.tau * 2) * self.w * .025
            y = int(self.h * .83 - height + math.sin(t * math.tau * 2) * self.h * .004)
            image.alpha_composite(sprite, (int(x - width / 2), y))
        return image.convert("RGB").tobytes()

    def render(self, *, scenes, audio, output, target_seconds=55, subtitle_path=None):
        output = Path(output)
        self.prepare(scenes, output.with_suffix(".art"))
        return super().render(scenes=scenes, audio=audio, output=output,
                              target_seconds=target_seconds, subtitle_path=subtitle_path)
