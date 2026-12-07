from app.production.longform import waveform_style_for


def test_waveform_visual_style_is_deterministic_and_varied():
    first = waveform_style_for("song-one")
    assert first == waveform_style_for("song-one")
    assert first["mode"] in {"cline", "p2p", "bar", "line", "point"}
    assert first["width"] > 1000
    assert first["height"] >= 160

    modes = {waveform_style_for(f"song-{index}")["mode"] for index in range(100)}
    assert modes == {"cline", "p2p", "bar", "line", "point"}
