"""Hard media QC gates. Invalid or silent media must never reach publication."""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path


class MediaQCError(RuntimeError):
    pass


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MediaQCError(f"media inspection failed: {exc}") from exc
    return result.stdout


def inspect_media(path: str | Path, *, require_audio: bool = False,
                  minimum_duration: float = 1.0, minimum_audio_rms_db: float = -45.0) -> dict:
    """Validate container, streams, duration and (when required) audible audio.

    Uses ffprobe/ffmpeg rather than trusting file extension or a non-empty file.
    The -45 dB RMS floor is deliberately conservative; it rejects silence and
    near-silence such as the previous -91 dB deliverable.
    """
    media = Path(path)
    if not media.is_file() or media.stat().st_size < 4096:
        raise MediaQCError("media file is missing or implausibly small")
    raw = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size:stream=codec_type,codec_name,duration,width,height",
        "-of", "json", str(media),
    ])
    try:
        probe = json.loads(raw)
        duration = float(probe.get("format", {}).get("duration") or 0)
        streams = probe.get("streams") or []
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise MediaQCError(f"ffprobe returned invalid metadata: {exc}") from exc
    if not math.isfinite(duration) or duration < minimum_duration:
        raise MediaQCError(f"duration {duration:.3f}s is below minimum {minimum_duration:.3f}s")
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if not video:
        raise MediaQCError("video stream is missing")
    if require_audio and not audio:
        raise MediaQCError("audio stream is missing")
    audio_rms_db = None
    if require_audio:
        # astats reports RMS level per channel; use the worst (quietest) channel
        # to prevent a single audible channel masking a silent stereo channel.
        stats = _run([
            "ffmpeg", "-hide_banner", "-nostats", "-i", str(media),
            "-vn", "-af", "astats=metadata=0:reset=0", "-f", "null", "-",
        ])
        values = []
        for line in stats.splitlines():
            if "RMS level dB:" in line:
                try:
                    values.append(float(line.rsplit(":", 1)[1].strip()))
                except ValueError:
                    pass
        if not values or not all(math.isfinite(v) for v in values):
            raise MediaQCError("audio RMS measurement is unavailable")
        audio_rms_db = min(values)
        if audio_rms_db < minimum_audio_rms_db:
            raise MediaQCError(
                f"audio is silent or too quiet: RMS {audio_rms_db:.1f} dB "
                f"(minimum {minimum_audio_rms_db:.1f} dB)"
            )
    return {
        "ok": True, "duration_seconds": duration, "size_bytes": media.stat().st_size,
        "video_codec": video[0].get("codec_name"),
        "audio_codec": audio[0].get("codec_name") if audio else None,
        "audio_rms_db": audio_rms_db,
    }
