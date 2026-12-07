import pytest

from app.content.music_genres import GENRES, classify_profile_genre, normalize_genre


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("genre:sad", "sad"), ("genre:party", "party"),
        ("genre:motivation", "motivation"), ("genre:workout", "workout"),
        ("genre:lo-fi", "lo_fi"), ("genre:hip-hop", "hip_hop"),
        ("genre:afrobeats", "afrobeat"), ("genre:R&B", "r_and_b"),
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
        ("", "dark drift phonk with distorted bass", "phonk"),
        ("", "lo-fi beats for study", "lo_fi"),
        ("", "cinematic orchestral soundtrack", "orchestral"),
        ("", "amapiano afrobeat", "afrobeat"),
    ],
)
def test_genre_classification_uses_profile_context(emotional_state, direction, expected):
    assert classify_profile_genre(emotional_state=emotional_state, musical_direction=direction) == expected


def test_unmatched_profile_is_not_mislabelled_as_motivation():
    assert classify_profile_genre(personality="quiet and observant", story="") == "other"


def test_classifier_uses_word_boundaries():
    # "love" must not match the substring in "gloves".
    assert classify_profile_genre(musical_direction="gloves and quiet") == "other"


def test_taxonomy_is_broad_and_aliases_normalize():
    assert len(GENRES) >= 35
    assert normalize_genre("Lo-Fi") == "lo_fi"
    assert normalize_genre("Hip-Hop") == "hip_hop"
    assert normalize_genre("Afrobeats") == "afrobeat"
    assert normalize_genre("R&B") == "r_and_b"


def test_unknown_genre_is_rejected():
    with pytest.raises(ValueError, match="Unsupported music genre"):
        normalize_genre("ambient-space-opera")


def test_track_can_belong_to_multiple_categories():
    from app.content.music_genres import classify_profile_genres
    assert set(classify_profile_genres(
        musical_direction="sad dark phonk with distorted bass"
    )) == {"phonk", "sad", "dark"}


def test_multiple_explicit_genre_tags_are_preserved():
    from app.content.music_genres import classify_profile_genres
    assert classify_profile_genres(tags=["genre:sad", "genre:phonk"]) == ["sad", "phonk"]
