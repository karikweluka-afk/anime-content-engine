import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from PIL import ImageChops

from app.animation.rigged_2d import Rigged2DRenderer, normalize_scene, render_frame


SCENE = {
    "action": "Ruin unleashes necromancy as the Radiant Champion charges",
    "dialogue": "Your donation is non-refundable.",
    "animation": {
        "background": "cathedral",
        "characters": [
            {"name": "Ruin", "action": "cast", "position": "left", "emotion": "menacing"},
            {"name": "Radiant Champion", "action": "attack", "position": "right", "emotion": "righteous"},
        ],
        "effects": ["necromancy", "holy", "radiant"],
        "duration_seconds": 5,
    },
}


def test_rigged_scene_has_distinct_faction_characters_and_valid_actions():
    scene = normalize_scene(SCENE)
    assert scene["background"] == "cathedral"
    assert [c["kind"] for c in scene["characters"]] == ["undead", "knight"]
    assert [c["action"] for c in scene["characters"]] == ["cast", "attack"]


def test_rigged_animation_frames_change_over_time():
    first = render_frame(SCENE, 0.05, width=360, height=640)
    later = render_frame(SCENE, 0.65, width=360, height=640)
    assert first.size == (360, 640)
    assert ImageChops.difference(first, later).getbbox() is not None


def test_unknown_scene_values_fail_to_safe_supported_defaults():
    scene = normalize_scene({
        "animation": {
            "background": "unknown-world",
            "characters": [{"name": "Ruin", "action": "explode-everything", "position": "somewhere"}],
        }
    })
    assert scene["background"] == "battlefield"
    assert scene["characters"][0]["action"] == "idle"
    assert scene["characters"][0]["position"] == "center"


def _silence(path, seconds=5):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(bytes(2 * 16000 * seconds))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is required for encoded-video integration test")
def test_rigged_renderer_produces_real_animated_video(tmp_path):
    audio = tmp_path / "silence.wav"
    output = tmp_path / "animated.mp4"
    _silence(audio)
    renderer = Rigged2DRenderer(width=320, height=568, fps=6)
    renderer.render(scenes=[SCENE], audio=audio, output=output, target_seconds=5)
    assert output.is_file() and output.stat().st_size > 1000
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(output)],
        check=True, capture_output=True, text=True,
    )
    assert 4.5 <= float(probe.stdout.strip()) <= 5.5


def test_character_faction_cannot_be_overridden_by_generated_metadata():
    scene = normalize_scene({
        "animation": {
            "characters": [
                {"name": "Ruin", "faction": "holy", "action": "cast", "position": "left"},
                {"name": "Radiant Champion", "faction": "undead", "action": "attack", "position": "right"},
            ]
        }
    })
    assert [item["kind"] for item in scene["characters"]] == ["undead", "knight"]


def test_unknown_character_is_rejected_instead_of_given_a_random_faction():
    with pytest.raises(ValueError, match="Unknown recurring animation character"):
        normalize_scene({
            "animation": {
                "characters": [{"name": "New Random Character", "action": "attack", "position": "left"}]
            }
        })


def test_camera_language_changes_the_rendered_composition():
    import copy
    close_scene = copy.deepcopy(SCENE)
    close_scene["animation"]["camera"] = "push_in"
    wide = render_frame(SCENE, 0.5, width=360, height=640)
    close = render_frame(close_scene, 0.5, width=360, height=640)
    assert ImageChops.difference(wide, close).getbbox() is not None


def test_renderer_preserves_normalized_scene_staging():
    raw = render_frame(SCENE, 0.4, width=360, height=640)
    normalized = normalize_scene(SCENE)
    from_normalized = render_frame(normalized, 0.4, width=360, height=640)
    assert ImageChops.difference(raw, from_normalized).getbbox() is None


def test_story_bible_holy_faction_names_resolve_to_white_gold_rigs():
    scene = normalize_scene({
        "animation": {"characters": [
            {"name": "The Grand Inquisitor", "action": "cast", "position": "left"},
            {"name": "The Divine Administrator", "action": "talk", "position": "right"},
            {"name": "Saint Aurelia", "action": "cast", "position": "center"},
        ]}
    })
    assert [item["kind"] for item in scene["characters"]] == ["knight", "knight", "maiden"]
