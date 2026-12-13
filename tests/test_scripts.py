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


def test_script_qa_rejects_generic_opening_before_the_story_hook():
    narration = "Welcome back to the channel. " + " ".join(
        ["The latest episode changes everything for the heroes."] * 14
    )
    result = validate_script(narration, 50)
    assert not result.approved
    assert any("generic introduction" in issue for issue in result.issues)
