from pathlib import Path
import importlib.util

SCRIPT_PATH = Path(__file__).resolve().parents[1] / 'scripts' / 'validate_config.py'
SPEC = importlib.util.spec_from_file_location('validate_config', SCRIPT_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
validate = MODULE.validate


def test_checked_in_provider_release_and_env_configuration_is_valid():
    root = Path(__file__).resolve().parents[1]
    assert validate(
        root / "config/providers.yaml",
        root / "config/releases.yaml",
        root / ".env.example",
    ) == []


def test_validator_rejects_missing_provider_environment_variable(tmp_path):
    providers = tmp_path / "providers.yaml"
    releases = tmp_path / "releases.yaml"
    env = tmp_path / ".env.example"
    providers.write_text(
        """providers:
  - id: test
    kind: llm
    adapter: groq
    capabilities: [text_generation]
    license_status: commercial_ok
    metadata:
      api_key_env: MISSING_API_KEY
""",
        encoding="utf-8",
    )
    releases.write_text("monitors: []\n", encoding="utf-8")
    env.write_text("ACE_API_KEY=placeholder\n", encoding="utf-8")
    errors = validate(providers, releases, env)
    assert any("MISSING_API_KEY" in error for error in errors)


def test_validator_rejects_duplicate_release_monitor_ids(tmp_path):
    providers = tmp_path / "providers.yaml"
    releases = tmp_path / "releases.yaml"
    env = tmp_path / ".env.example"
    providers.write_text(
        """providers:
  - id: local
    kind: image
    adapter: procedural_image
    capabilities: [image_generation]
    license_status: commercial_ok
""",
        encoding="utf-8",
    )
    releases.write_text(
        """monitors:
  - id: same
    name: one
    adapter: manga_plus
    url: https://example.com/one
    medium: manga
    series_id: one
    series_title: One
  - id: same
    name: two
    adapter: manga_plus
    url: https://example.com/two
    medium: manga
    series_id: two
    series_title: Two
""",
        encoding="utf-8",
    )
    env.write_text("ACE_API_KEY=placeholder\n", encoding="utf-8")
    errors = validate(providers, releases, env)
    assert any("duplicate release monitor id" in error for error in errors)


def test_anilist_adapter_is_registered_by_runtime_builder(tmp_path):
    from app.runtime.build import build_monitor
    config = tmp_path / "releases.yaml"
    config.write_text(
        """monitors:
  - id: anime-one
    name: anime-one
    adapter: anilist
    medium: anime
    series_id: anime-one
    series_title: Anime One
    media_id: 12345
    max_catchup: 2
""",
        encoding="utf-8",
    )
    monitor = build_monitor(str(config))
    assert len(monitor.adapters) == 1
    assert monitor.adapters[0].media_id == 12345
    assert monitor.adapters[0].max_catchup == 2
