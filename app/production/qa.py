import json
import subprocess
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


def _probe_streams(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout).get("streams", [])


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

    if Path(audio_path).is_file():
        try:
            if not any(s.get("codec_type") == "audio" for s in _probe_streams(audio_path)):
                errors.append("audio:no_audio_stream")
        except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
            errors.append("audio:probe_failed")
    if Path(video_path).is_file():
        try:
            streams = _probe_streams(video_path)
            videos = [s for s in streams if s.get("codec_type") == "video"]
            audios = [s for s in streams if s.get("codec_type") == "audio"]
            if not videos:
                errors.append("video:no_video_stream")
            elif int(videos[0].get("height", 0)) <= int(videos[0].get("width", 0)):
                errors.append("video:not_portrait")
            if not audios:
                errors.append("video:no_audio_stream")
        except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
            errors.append("video:probe_failed")
    return {"ok": not errors, "errors": errors}
