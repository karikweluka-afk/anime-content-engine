"""Restore ACE-Step in a Kaggle session without reinstalling existing components.

Run with the notebook's Python. Files under the chosen working directory are
retained on success. The isolated ACE environment uses Python 3.12.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys


def run(args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def checkpoints_present(root, *, with_lm=False):
    folders = ("acestep-v15-turbo", "vae", "Qwen3-Embedding-0.6B")
    if with_lm:
        folders += ("acestep-5Hz-lm-1.7B",)
    return all(any(p.is_file() and p.stat().st_size > 0
                   for p in (root / name).rglob("*.safetensors"))
               for name in folders)


def environment_ready(python, env):
    if not python.is_file():
        return False
    result = subprocess.run(
        [str(python), "-c", "import torch, acestep; assert torch.cuda.is_available()"],
        env=env, capture_output=True, text=True,
    )
    return result.returncode == 0


def bootstrap(working, *, with_lm=False):
    working = Path(working).resolve()
    working.mkdir(parents=True, exist_ok=True)
    ace = working / "ACE-Step-1.5"
    python = ace / ".venv/bin/python"
    env = os.environ.copy()
    env.update(CUDA_VISIBLE_DEVICES="0", MPLBACKEND="Agg")
    if not ace.exists():
        run(["git", "clone", "https://github.com/ACE-Step/ACE-Step-1.5.git", ace])
    if not (ace / "pyproject.toml").is_file():
        raise RuntimeError(f"ACE-Step checkout is incomplete: {ace}")
    if not environment_ready(python, env):
        tools = Path("/tmp/ace-uv-tools")
        uv_env = env.copy()
        uv_env["PYTHONPATH"] = str(tools)
        probe = subprocess.run([sys.executable, "-m", "uv", "--version"],
                               env=uv_env, capture_output=True)
        if probe.returncode:
            run([sys.executable, "-m", "pip", "install", "--target", tools, "uv"])
        run([sys.executable, "-m", "uv", "sync", "--python", "3.12",
             "--link-mode", "copy"], cwd=ace, env=uv_env)
        if not environment_ready(python, env):
            raise RuntimeError("ACE-Step environment cannot compute on GPU 0")
    else:
        print("Reusing ACE-Step environment", flush=True)
    checkpoints = ace / "checkpoints"
    if not checkpoints_present(checkpoints, with_lm=with_lm):
        if with_lm:
            run([python, "-m", "acestep.model_downloader"], cwd=ace, env=env)
        else:
            checkpoints.mkdir(parents=True, exist_ok=True)
            download = (
                "from huggingface_hub import snapshot_download; "
                "import sys; snapshot_download(repo_id='ACE-Step/Ace-Step1.5', "
                "local_dir=sys.argv[1], allow_patterns=['acestep-v15-turbo/*', "
                "'vae/*', 'Qwen3-Embedding-0.6B/*'])"
            )
            run([python, "-c", download, checkpoints], cwd=ace, env=env)
        if not checkpoints_present(checkpoints, with_lm=with_lm):
            raise RuntimeError("Expected ACE-Step checkpoint files are missing")
    else:
        print("Reusing ACE-Step checkpoints", flush=True)
    print(f"ACE-Step ready: {python}", flush=True)
    return python


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working", default="/kaggle/working")
    parser.add_argument("--with-lm", action="store_true",
                        help="Also download the optional 1.7B planning model")
    args = parser.parse_args()
    bootstrap(args.working, with_lm=args.with_lm)
