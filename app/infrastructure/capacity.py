from __future__ import annotations

from dataclasses import dataclass, asdict
from collections import defaultdict
from typing import Iterable


@dataclass(frozen=True)
class ResourceBudget:
    name: str
    daily_units: float
    units_per_short: float = 0.0
    units_per_longform: float = 0.0
    pool: str = ""

    def short_capacity(self) -> float:
        return float("inf") if self.units_per_short <= 0 else self.daily_units / self.units_per_short

    def longform_capacity(self) -> float:
        return float("inf") if self.units_per_longform <= 0 else self.daily_units / self.units_per_longform


def _pool_capacity(budgets: list[ResourceBudget], attr: str, units_attr: str) -> dict[str, float]:
    grouped: dict[str, float] = defaultdict(float)
    for b in budgets:
        units = getattr(b, units_attr)
        if units > 0:
            grouped[b.pool or b.name] += b.daily_units / units
    return dict(grouped)


def production_capacity(budgets: Iterable[ResourceBudget], *, longform_reserved: int = 0) -> dict:
    """Calculate capacity from shared pools.

    Providers in the same pool are interchangeable and therefore additive.
    Different pools are independent constraints; production is limited by the
    tightest pool after provider capacities have been summed.
    """
    budgets = list(budgets)
    short_pools = _pool_capacity(budgets, "short_capacity", "units_per_short")
    long_pools = _pool_capacity(budgets, "longform_capacity", "units_per_longform")
    shorts = min(short_pools.values()) if short_pools else float("inf")
    longforms = min(long_pools.values()) if long_pools else float("inf")
    longforms = max(0.0, longforms - longform_reserved)
    return {
        "shorts_per_day": None if shorts == float("inf") else int(shorts),
        "longforms_per_day": None if longforms == float("inf") else int(longforms),
        "short_pool_limits": {k: int(v) for k, v in short_pools.items()},
        "longform_pool_limits": {k: int(v) for k, v in long_pools.items()},
        "short_limits": {b.name: (None if b.units_per_short <= 0 else int(b.short_capacity())) for b in budgets},
        "longform_limits": {b.name: (None if b.units_per_longform <= 0 else int(b.longform_capacity())) for b in budgets},
        "budgets": [asdict(b) for b in budgets],
    }
