from app.production.visuals import build_visual_plan


def test_visual_plan():
    shots = build_visual_plan("One two three four five six seven eight", 40)
    assert shots
    assert sum(s.duration for s in shots) == 40
    assert all(s.prompt for s in shots)
