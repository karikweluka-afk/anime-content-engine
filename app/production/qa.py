from pathlib import Path


def validate_artifact(path, *, min_bytes=100):
    p = Path(path)
    errors = []
    if not p.exists():
        errors.append("missing")
    elif not p.is_file():
        errors.append("not_a_file")
    elif p.stat().st_size < min_bytes:
        errors.append("too_small")
    return errors


def validate_short(*, script, audio_path, video_path, duration,
                   min_seconds=15, max_seconds=60):
    errors = []
    if not str(script).strip():
        errors.append("empty_script")
    errors.extend(f"audio:{e}" for e in validate_artifact(audio_path))
    errors.extend(f"video:{e}" for e in validate_artifact(video_path))
    if duration < min_seconds:
        errors.append("too_short")
    if duration > max_seconds:
        errors.append("too_long")
    return {"ok": not errors, "errors": errors}
