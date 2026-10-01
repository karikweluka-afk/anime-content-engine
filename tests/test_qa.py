from app.production.qa import validate_short


def test_qa():
    result = validate_short(
        script="test",
        audio_path="/definitely/missing",
        video_path="/definitely/missing",
        duration=50,
    )
    assert not result["ok"]
    assert "audio:missing" in result["errors"]
