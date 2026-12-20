import json
from PIL import Image
from app.animation.generated_art import GeneratedArtRenderer, remove_green_matte


def test_green_matte_preserves_foreground():
    image = Image.new("RGB", (3, 3), (0, 255, 0))
    image.putpixel((1, 1), (30, 30, 30))
    sprite = remove_green_matte(image)
    assert sprite.size == (1, 1)
    assert sprite.getpixel((0, 0)) == (30, 30, 30, 255)


def test_prepare_records_assets_and_composes(tmp_path):
    renderer = GeneratedArtRenderer.__new__(GeneratedArtRenderer)
    renderer.layers = {}
    renderer.model_path = "test-model"
    renderer.model_revision = "test-revision"
    renderer.license_basis = "test"
    renderer.w, renderer.h = 120, 200
    def generate(prompt, seed):
        image = Image.new("RGB", (20, 30), (0, 255, 0))
        image.paste((20, 20, 20), (5, 5, 15, 25))
        return image
    renderer._generate = generate
    scene = {"animation": {"background": "crypt", "characters": [
        {"name": "Ashen Warden", "action": "walk", "position": "center"}
    ]}}
    manifest = renderer.prepare([scene], tmp_path)
    assert len(manifest["assets"]) == 2
    assert json.loads((tmp_path / "manifest.json").read_text())["revision"] == "test-revision"
    from app.animation.rigged_2d import normalize_scene
    assert len(renderer.frame_bytes(normalize_scene(scene), 0)) == 120 * 200 * 3
