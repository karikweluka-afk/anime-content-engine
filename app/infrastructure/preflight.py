from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class HostProbe:
    python: str
    platform: str
    cpu_count: int
    memory_mb: int | None
    disk_free_gb: float | None
    ffmpeg: bool
    ffprobe: bool
    docker: bool


def _memory_mb() -> int | None:
    try:
        text = Path("/proc/meminfo").read_text()
        for line in text.splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        return None
    return None


def _disk_free_gb(path: str = ".") -> float | None:
    try:
        return shutil.disk_usage(path).free / (1024 ** 3)
    except OSError:
        return None


def _tool(name: str) -> bool:
    return shutil.which(name) is not None


def probe_host(path: str = ".") -> HostProbe:
    return HostProbe(
        python=platform.python_version(),
        platform=platform.platform(),
        cpu_count=os.cpu_count() or 1,
        memory_mb=_memory_mb(),
        disk_free_gb=round(_disk_free_gb(path), 2) if _disk_free_gb(path) is not None else None,
        ffmpeg=_tool("ffmpeg"),
        ffprobe=_tool("ffprobe"),
        docker=_tool("docker"),
    )


def check_requirements(probe: HostProbe, *, min_memory_mb: int = 2048, min_disk_gb: float = 10.0) -> dict[str, Any]:
    checks = {
        "python": sys.version_info >= (3, 11),
        "ffmpeg": probe.ffmpeg,
        "ffprobe": probe.ffprobe,
        "memory": probe.memory_mb is None or probe.memory_mb >= min_memory_mb,
        "disk": probe.disk_free_gb is None or probe.disk_free_gb >= min_disk_gb,
    }
    return {"ok": all(checks.values()), "checks": checks, "probe": asdict(probe)}


def render_benchmark(seconds: int = 10, width: int = 1080, height: int = 1920) -> dict[str, Any]:
    """Run a small deterministic FFmpeg benchmark. Returns no media path."""
    if not _tool("ffmpeg"):
        return {"ok": False, "error": "ffmpeg not installed"}
    import tempfile, time
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "benchmark.mp4"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r=30",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", str(out),
        ]
        started = time.perf_counter()
        proc = subprocess.run(cmd, capture_output=True, text=True)
        elapsed = time.perf_counter() - started
        if proc.returncode != 0:
            return {"ok": False, "error": proc.stderr[-1000:], "elapsed_seconds": elapsed}
        speed = seconds / elapsed if elapsed else 0.0
        return {"ok": True, "elapsed_seconds": round(elapsed, 3), "speed_x": round(speed, 2), "duration_seconds": seconds}
