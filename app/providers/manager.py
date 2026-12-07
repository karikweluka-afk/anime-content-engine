import json
import os
from pathlib import Path
import yaml

from app.providers.factory import build_adapter
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter


class ProviderManager:
    """Loads configured providers and attaches only providers with credentials."""

    def __init__(self, config_path="config/providers.yaml", registry=None):
        self.config_path = Path(config_path)
        self.registry = registry or ProviderRegistry()
        self.router = ResourceRouter(self.registry)

    def load(self):
        data = yaml.safe_load(self.config_path.read_text()) or {}
        for item in data.get("providers", []):
            if not item.get("enabled", True):
                continue
            provider_id = item["id"]
            metadata = dict(item.get("metadata", {}))
            self.registry.register(
                provider_id,
                item["kind"],
                item["adapter"],
                item.get("capabilities", []),
                license_status=item.get("license_status", "unknown"),
                metadata=metadata,
            )
            capacity = item.get("capacity", {})
            self.registry.set_capacity(
                provider_id,
                remaining=capacity.get("remaining"),
                limit_value=capacity.get("limit"),
                reset_at=capacity.get("reset_at"),
                health="unknown",
            )
            confirmation_env = metadata.get("free_tier_confirmation_env")
            if confirmation_env and os.getenv(confirmation_env, "0") != "1":
                self.registry.set_capacity(provider_id, health="budget_disabled")
                continue
            cost_tier = metadata.get("cost_tier", "free")
            if cost_tier in {"paid", "external_compute"} and os.getenv("ALLOW_PAID_PROVIDERS", "0") != "1":
                self.registry.set_capacity(provider_id, health="budget_disabled")
                continue
            try:
                adapter = build_adapter({
                    "id": provider_id,
                    "adapter": item["adapter"],
                    "metadata_json": json.dumps(metadata),
                })
            except RuntimeError:
                # Missing credentials: leave provider registered but unavailable.
                self.registry.set_capacity(provider_id, health="missing_credentials")
                continue
            self.router.attach(provider_id, adapter)
        return self.router
