import pytest

from app.content.music_genres import classify_profile_genre, normalize_genre


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("genre:sad", "sad"),
        ("genre:party", "party"),
        ("genre:motivation", "motivation"),
        ("genre:workout", "workout"),
    ],
)
def test_explicit_genre_tags_are_respected(tag, expected):
    assert classify_profile_genre(tags=[tag], emotional_state="anything") == expected


@pytest.mark.parametrize(
    ("emotional_state", "direction", "expected"),
    [
        ("grief and loneliness", "melancholic piano", "sad"),
        ("celebration", "upbeat dance and club", "party"),
        ("determination", "inspiring perseverance", "motivation"),
        ("intense training", "heavy drums and adrenaline", "workout"),
    ],
)
def test_genre_classification_uses_profile_context(emotional_state, direction, expected):
    assert classify_profile_genre(
        emotional_state=emotional_state, musical_direction=direction
    ) == expected


def test_unknown_genre_is_rejected():
    with pytest.raises(ValueError, match="Unsupported music genre"):
        normalize_genre("ambient")
