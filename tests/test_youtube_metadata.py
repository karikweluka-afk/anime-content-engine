from app.youtube.metadata import build_video_metadata


def test_metadata_builder_bounds_titles_tags_and_keeps_short_upload_private():
    result = build_video_metadata(
        title="A very long generated anime recap title that would exceed YouTube's title limit if copied without checking",
        hook="The reveal changes everything.",
        summary="A concise recap of the new episode.",
        series="Example Series",
        medium="anime",
        angle="revelation",
        is_short=True,
    )
    assert 1 <= len(result.title) <= 100
    assert result.privacy == "private"
    assert len(result.tags) <= 15
    assert all(1 <= len(tag) <= 30 for tag in result.tags)
    assert "#Shorts" in result.description
    assert "Example Series" in result.description


def test_music_metadata_uses_music_specific_tags_and_hashtags():
    result = build_video_metadata(
        title="Dark Anime Music Mix", medium="music", series="DEAD SERVER",
        summary="Original instrumental dark fantasy soundtrack.",
    )
    assert "#AnimeMusic" in result.description
    assert "anime music" in result.tags
    assert "anime shorts" not in result.tags


def test_music_metadata_clarifies_unlabelled_character_title_as_original_instrumental():
    result = build_video_metadata(
        title="Ruin — DEAD SERVER", medium="music", series="DEAD SERVER",
    )
    assert "Original Dark Anime Instrumental" in result.title
    assert len(result.title) <= 100
