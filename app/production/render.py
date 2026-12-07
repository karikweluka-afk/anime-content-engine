import shutil
import subprocess
from pathlib import Path


class FFmpegRenderer:
    def __init__(self, ffmpeg="ffmpeg"):
        self.ffmpeg = ffmpeg

    def available(self):
        return shutil.which(self.ffmpeg) is not None

    def render(self, *, audio, visuals, output, width=1080, height=1920, fps=30,
               visual_durations=None):
        """Render a vertical short from a timed sequence of distinct stills.

        A single path remains supported for callers that intentionally need one
        still. Multiple paths are looped for their assigned shot durations and
        joined before the narration audio is mapped.
        """
        if not self.available():
            raise RuntimeError("ffmpeg is not installed")
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        image_paths = [Path(p) for p in visuals] if isinstance(visuals, (list, tuple)) else [Path(visuals)]
        if not image_paths or any(not p.is_file() for p in image_paths):
            raise ValueError("Every visual shot must reference an existing image")
        if visual_durations is None:
            durations = [None] * len(image_paths)
        else:
            durations = [float(x) for x in visual_durations]
            if len(durations) != len(image_paths) or any(x <= 0 for x in durations):
                raise ValueError("visual_durations must contain one positive duration per image")

        cmd = [self.ffmpeg, "-y"]
        for path, duration in zip(image_paths, durations):
            cmd += ["-loop", "1", "-framerate", str(fps)]
            if duration is not None:
                cmd += ["-t", f"{duration:.3f}"]
            cmd += ["-i", str(path)]
        audio_index = len(image_paths)
        cmd += ["-i", str(audio)]
        filters = []
        labels = []
        for index in range(len(image_paths)):
            label = f"shot{index}"
            filters.append(
                f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p[{label}]"
            )
            labels.append(f"[{label}]")
        if len(labels) == 1:
            filters.append(f"{labels[0]}null[vout]")
        else:
            filters.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[vout]")
        cmd += [
            "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", f"{audio_index}:a:0",
            "-r", str(fps), "-shortest", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(output),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return output
