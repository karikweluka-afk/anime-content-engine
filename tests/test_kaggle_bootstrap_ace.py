from pathlib import Path
from unittest.mock import patch

from scripts.kaggle_bootstrap_ace import bootstrap, checkpoints_present


def test_checkpoints_require_each_component(tmp_path):
    for name in ("acestep-v15-turbo", "acestep-5Hz-lm-1.7B", "vae", "Qwen3-Embedding-0.6B"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(b"weights")
    assert checkpoints_present(tmp_path)
    (tmp_path / "vae/model.safetensors").unlink()
    assert not checkpoints_present(tmp_path)


def test_existing_installation_is_reused(tmp_path):
    ace = tmp_path / "ACE-Step-1.5"
    ace.mkdir()
    (ace / "pyproject.toml").touch()
    with patch("scripts.kaggle_bootstrap_ace.environment_ready", return_value=True), \
         patch("scripts.kaggle_bootstrap_ace.checkpoints_present", return_value=True), \
         patch("scripts.kaggle_bootstrap_ace.run") as run:
        assert bootstrap(tmp_path) == ace / ".venv/bin/python"
        run.assert_not_called()
