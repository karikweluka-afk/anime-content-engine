from app.infrastructure.preflight import HostProbe, check_requirements


def test_preflight_passes_valid_host():
    p = HostProbe("3.12.1", "Linux", 2, 12000, 40, True, True, True)
    result = check_requirements(p)
    assert result["ok"] is True


def test_preflight_rejects_missing_ffmpeg():
    p = HostProbe("3.12.1", "Linux", 2, 12000, 40, False, True, True)
    result = check_requirements(p)
    assert result["ok"] is False
    assert result["checks"]["ffmpeg"] is False
