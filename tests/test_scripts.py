from app.content.brief import brief_from_item
from app.scripts.qa import validate_script, estimate_seconds


def test_brief_and_script_qa():
    brief = brief_from_item(
        {
            "id": "x",
            "type": "episode_summary",
            "title": "Episode 10",
            "spoiler_level": 1,
        },
        [],
    )
    assert brief.format == "anime_short"
    assert brief.target_seconds == 50

    text = " ".join(["This is a factual sentence about the episode."] * 15)
    assert 40 <= estimate_seconds(text) <= 50
    assert validate_script(text, 50).approved
