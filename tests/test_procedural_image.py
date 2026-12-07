import asyncio

from PIL import Image

from app.providers.image.procedural import ProceduralImageAdapter


def test_procedural_image_adapter_creates_original_vertical_art(tmp_path):
    output = tmp_path / "background.png"
    result = asyncio.run(ProceduralImageAdapter().execute(
        "image_generation",
        {
            "prompt": "dramatic anime-inspired chapter summary background",
            "output_path": str(output),
            "width": 540,
            "height": 960,
        },
    ))

    assert output.exists()
    with Image.open(output) as image:
        assert image.size == (540, 960)
        assert image.format == "PNG"
    assert result.metadata["rendered_locally"] is True
    assert result.metadata["third_party_content"] is False
