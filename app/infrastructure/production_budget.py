from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from app.infrastructure.capacity import ResourceBudget, production_capacity


@dataclass(frozen=True)
class BudgetPool:
    name: str
    budgets: tuple[ResourceBudget, ...]


def default_budget(*, text_units: float = 0, music_units: float = 0, youtube_uploads: float = 0) -> dict:
    """Shared-pool budget. Provider units in the same pool are additive, not backups."""
    budgets = [
        ResourceBudget("text", text_units, units_per_short=2, units_per_longform=2, pool="text"),
        ResourceBudget("music", music_units, units_per_longform=1, pool="music"),
        ResourceBudget("youtube", youtube_uploads, units_per_short=1, units_per_longform=1, pool="youtube"),
    ]
    return production_capacity(budgets)


def aggregate_provider_budgets(budgets: Iterable[ResourceBudget]) -> dict:
    """Return additive capacity for interchangeable providers, then constrain by separate pools."""
    return production_capacity(list(budgets))


def budgets_from_provider_rows(rows: Iterable[dict], *, capability: str, units_per_short: float = 0.0, units_per_longform: float = 0.0) -> list[ResourceBudget]:
    """Convert currently verified provider capacity into additive shared budgets.

    Only providers with finite, positive remaining capacity are counted. The
    provider registry remains the source of truth for live quota/reset state;
    this helper deliberately does not invent free capacity.
    """
    result = []
    for row in rows:
        capabilities = row.get("capabilities_json", [])
        if isinstance(capabilities, str):
            import json
            try:
                capabilities = json.loads(capabilities)
            except json.JSONDecodeError:
                capabilities = []
        if capability not in capabilities:
            continue
        remaining = row.get("remaining")
        if remaining is None or float(remaining) <= 0:
            continue
        metadata = row.get("metadata_json") or {}
        if isinstance(metadata, str):
            import json
            try:
                metadata = json.loads(metadata)
            except json.JSONDecodeError:
                metadata = {}
        pool = metadata.get("resource_pool") or capability
        result.append(ResourceBudget(str(row["id"]), float(remaining), units_per_short, units_per_longform, str(pool)))
    return result
