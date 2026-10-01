from app.production.subtitles import make_srt, timed_segments


def test_srt():
    segments = timed_segments(
        [{"text": "Hello world"}, {"text": "The reveal changes everything"}],
        10,
    )
    srt = make_srt(segments)
    assert "00:00:00,000 --> 00:00:05,000" in srt
    assert "The reveal changes everything" in srt
