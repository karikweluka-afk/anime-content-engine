import shutil
import subprocess
from pathlib import Path


class FFmpegRenderer:
    def __init__(self, ffmpeg="ffmpeg"):
        self.ffmpeg = ffmpeg

    def available(self):
        return shutil.which(self.ffmpeg) is not None

    def render(self, *, audio, visuals, output, width=1080, height=1920, fps=30):
        """Render a vertical video from an image/video input and audio.

        Real production profiles will add captions, transitions, overlays and
        duration handling. The command remains deterministic and reproducible.
        """
        if not self.available():
            raise RuntimeError("ffmpeg is not installed")

        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            self.ffmpeg, "-y",
            "-loop", "1", "-i", str(visuals),
            "-i", str(audio),
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                   f"crop={width}:{height}",
            "-r", str(fps),
            "-shortest",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(output),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        return output
