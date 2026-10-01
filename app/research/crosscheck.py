from collections import defaultdict
from dataclasses import dataclass


@dataclass
class CrossCheckResult:
    consensus: str | None
    confidence: float
    supporting_sources: list[str]
    conflicting_sources: list[str]


def crosscheck(claims):
    """Deterministic agreement check.

    claims: iterable of {"value": ..., "source_id": ...}
    No LLM is needed to determine simple source agreement.
    """
    groups = defaultdict(list)
    for claim in claims:
        groups[str(claim["value"])].append(claim["source_id"])

    if not groups:
        return CrossCheckResult(None, 0.0, [], [])

    ordered = sorted(groups.items(), key=lambda x: len(x[1]), reverse=True)
    value, sources = ordered[0]
    total = sum(len(v) for _, v in ordered)
    confidence = len(sources) / total if total else 0.0
    conflicts = [
        source for other_value, ids in ordered[1:] for source in ids
    ]

    return CrossCheckResult(value, confidence, sources, conflicts)
