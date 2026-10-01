import re
from dataclasses import dataclass


@dataclass
class QAResult:
    approved: bool
    issues: list[str]
    score: float


def estimate_seconds(text: str, words_per_minute=150) -> int:
    words = len(re.findall(r"\b[\w'-]+\b", text))
    return round(words / words_per_minute * 60)


def _valid_ids(values, allowed):
    return all(v in allowed for v in values)


def validate_script(narration: str, target_seconds=50, *, claims=None, source_ids=None, fact_ids=None):
    issues = []
    seconds = estimate_seconds(narration)
    source_ids = set(source_ids or [])
    fact_ids = set(fact_ids or [])

    if not narration.strip():
        issues.append("empty narration")

    lower = narration.lower()
    if seconds < max(15, target_seconds * 0.45):
        issues.append("script is substantially too short")
    if seconds > target_seconds * 1.5:
        issues.append("script is substantially too long")

    banned = ["[insert", "TODO", "lorem ipsum", "as an ai", "according to my research"]
    for term in banned:
        if term.lower() in lower:
            issues.append(f"placeholder/meta text detected: {term}")

    if re.search(r"\[(?:s|f)\d+\]", lower):
        issues.append("citation markers leaked into narration")

    if claims is not None:
        if not claims:
            issues.append("no claim-level evidence map")
        for i, claim in enumerate(claims):
            if not claim.get("text", "").strip():
                issues.append(f"claim {i+1} has no text")
            sids = claim.get("source_ids") or []
            fids = claim.get("fact_ids") or []
            if not sids and not fids:
                issues.append(f"claim {i+1} has no evidence")
            if not _valid_ids(sids, source_ids):
                issues.append(f"claim {i+1} references an unknown source")
            if not _valid_ids(fids, fact_ids):
                issues.append(f"claim {i+1} references an unknown fact")

    score = max(0.0, 1.0 - 0.15 * len(issues))
    return QAResult(not issues, issues, score)
