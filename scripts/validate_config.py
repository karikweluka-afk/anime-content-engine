#!/usr/bin/env python3
"""Validate checked-in provider, release-monitor and environment-template configuration."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

ROOT = Path(__file__).resolve().parents[1]
PROVIDER_KINDS = {"llm", "search", "tts", "music", "image"}
PROVIDER_ADAPTERS = {
    "gemini", "groq", "openrouter", "brave_search", "elevenlabs", "playht",
    "espeak", "ace_step", "eleven_music", "http_music", "procedural_music", "http_image",
    "procedural_image", "ollama",
}
RELEASE_ADAPTERS = {"official_page", "rss", "viz_catalog", "manga_plus", "anilist"}
LICENSE_STATES = {"commercial_ok", "requires_review", "unknown", "noncommercial_only"}
COST_TIERS = {"free", "free_local", "paid", "external_compute"}
LOCAL_FREE_ADAPTERS = {"espeak", "procedural_music", "procedural_image", "ollama"}
REMOTE_FREE_ADAPTERS = {"groq", "openrouter"}


def _load_yaml(path: Path) -> dict:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return value


def _is_https_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def validate(providers_path: Path, releases_path: Path, env_example_path: Path) -> list[str]:
    errors: list[str] = []
    providers = _load_yaml(providers_path).get("providers")
    if not isinstance(providers, list) or not providers:
        errors.append("providers.yaml: 'providers' must be a non-empty list")
        providers = []

    env_keys: set[str] = set()
    try:
        for line in env_example_path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^([A-Z][A-Z0-9_]*)=", line.strip())
            if match:
                env_keys.add(match.group(1))
    except OSError as exc:
        errors.append(f".env.example: {exc}")

    seen_provider_ids: set[str] = set()
    for index, item in enumerate(providers):
        where = f"providers[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where} must be a mapping")
            continue
        pid = item.get("id")
        if not isinstance(pid, str) or not pid.strip():
            errors.append(f"{where}.id must be a non-empty string")
        elif pid in seen_provider_ids:
            errors.append(f"duplicate provider id: {pid}")
        else:
            seen_provider_ids.add(pid)
        if item.get("kind") not in PROVIDER_KINDS:
            errors.append(f"{where}.kind is unsupported: {item.get('kind')!r}")
        if item.get("adapter") not in PROVIDER_ADAPTERS:
            errors.append(f"{where}.adapter is unsupported: {item.get('adapter')!r}")
        if item.get("license_status", "unknown") not in LICENSE_STATES:
            errors.append(f"{where}.license_status is invalid")
        capabilities = item.get("capabilities")
        if not isinstance(capabilities, list) or not capabilities or not all(isinstance(x, str) and x for x in capabilities):
            errors.append(f"{where}.capabilities must be a non-empty string list")
        metadata = item.get("metadata") or {}
        if not isinstance(metadata, dict):
            errors.append(f"{where}.metadata must be a mapping")
            metadata = {}
        cost_tier = metadata.get("cost_tier")
        if cost_tier not in COST_TIERS:
            errors.append(f"{where}.metadata.cost_tier must be explicit and valid")
        if cost_tier == "free" and not metadata.get("free_tier_confirmation_env"):
            errors.append(f"{where}.metadata.free_tier_confirmation_env is required for remote free providers")
        if cost_tier == "free" and item.get("adapter") not in REMOTE_FREE_ADAPTERS:
            errors.append(f"{where}.adapter is not approved for remote free-tier use")
        if cost_tier == "free_local" and item.get("adapter") not in LOCAL_FREE_ADAPTERS:
            errors.append(f"{where}.adapter is not approved for local free-tier use")
        for key in ("api_key_env", "user_id_env", "free_tier_confirmation_env"):
            env_name = metadata.get(key)
            if env_name and env_name not in env_keys:
                errors.append(f"{where}.metadata.{key}={env_name!r} is absent from .env.example")
        enabled_env = item.get("enabled_env")
        if enabled_env and enabled_env not in env_keys:
            errors.append(f"{where}.enabled_env={enabled_env!r} is absent from .env.example")
        if item.get("enabled", True) not in (True, False):
            errors.append(f"{where}.enabled must be boolean")

    monitors = _load_yaml(releases_path).get("monitors")
    if not isinstance(monitors, list):
        errors.append("releases.yaml: 'monitors' must be a list")
        monitors = []
    seen_monitor_ids: set[str] = set()
    for index, monitor in enumerate(monitors):
        where = f"monitors[{index}]"
        if not isinstance(monitor, dict):
            errors.append(f"{where} must be a mapping")
            continue
        mid = monitor.get("id")
        if not isinstance(mid, str) or not mid.strip():
            errors.append(f"{where}.id must be a non-empty string")
        elif mid in seen_monitor_ids:
            errors.append(f"duplicate release monitor id: {mid}")
        else:
            seen_monitor_ids.add(mid)
        adapter = monitor.get("adapter")
        if adapter not in RELEASE_ADAPTERS:
            errors.append(f"{where}.adapter is unsupported: {adapter!r}")
        if not monitor.get("name"):
            errors.append(f"{where}.name is required")
        if adapter != "anilist" and not _is_https_url(monitor.get("url")):
            errors.append(f"{where}.url must be an absolute HTTPS URL")
        if adapter in {"official_page", "rss", "manga_plus", "anilist"}:
            for field in ("medium", "series_id", "series_title"):
                if not monitor.get(field):
                    errors.append(f"{where}.{field} is required for {adapter}")
        if adapter == "viz_catalog":
            series = monitor.get("series")
            if not isinstance(series, list) or not series:
                errors.append(f"{where}.series must be a non-empty list")
            else:
                for s_index, series_item in enumerate(series):
                    if not isinstance(series_item, dict) or not series_item.get("series_id") or not series_item.get("series_title"):
                        errors.append(f"{where}.series[{s_index}] needs series_id and series_title")
        if adapter == "anilist" and not monitor.get("media_id"):
            errors.append(f"{where}.media_id is required for anilist")
        if "required_official_sources" in monitor and int(monitor["required_official_sources"]) < 1:
            errors.append(f"{where}.required_official_sources must be >= 1")

    if "ACE_API_KEY" not in env_keys:
        errors.append(".env.example must declare ACE_API_KEY")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--providers", type=Path, default=ROOT / "config/providers.yaml")
    parser.add_argument("--releases", type=Path, default=ROOT / "config/releases.yaml")
    parser.add_argument("--env-example", type=Path, default=ROOT / ".env.example")
    args = parser.parse_args()
    try:
        errors = validate(args.providers, args.releases, args.env_example)
    except ValueError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Configuration validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
