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


def validate_script(narration: str, target_seconds=50, *, claims=None, source_ids=None, fact_ids=None, source_texts=None):
    issues = []
    seconds = estimate_seconds(narration)
    source_ids = set(source_ids or [])
    fact_ids = set(fact_ids or [])
    source_texts = source_texts or {}

    if not narration.strip():
        issues.append("empty narration")

    lower = narration.lower()
    if seconds < max(15, target_seconds * 0.45):
        issues.append("script is substantially too short")
    if seconds > target_seconds * 1.5:
        issues.append("script is substantially too long")
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", narration.strip()) if part.strip()]
    if sentences:
        opening = sentences[0]
        opening_words = len(re.findall(r"\b[\w'-]+\b", opening))
        if opening_words > 20:
            issues.append("opening hook is too slow; first sentence exceeds 20 words")
        if re.match(r"^(hey everyone|hey guys|welcome back|in today's video|today we are going to|today we're going to)", opening, re.I):
            issues.append("opening starts with a greeting or generic introduction instead of a hook")

    banned = ["[insert", "TODO", "lorem ipsum", "as an ai", "according to my research"]
    for term in banned:
        if term.lower() in lower:
            issues.append(f"placeholder/meta text detected: {term}")

    if re.search(r"\[(?:s|f)\d+\]", lower):
        issues.append("citation markers leaked into narration")

    if claims is not None:
        if not isinstance(claims, list) or not claims:
            issues.append("no claim-level evidence map")
            claims = []
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", narration.strip()) if part.strip()]
        normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()
        claim_texts = [normalize(claim.get("text", "")) for claim in claims if isinstance(claim, dict)]
        sentence_texts = [normalize(sentence) for sentence in sentences]
        if len(claims) != len(sentences) or sorted(claim_texts) != sorted(sentence_texts):
            issues.append("claim map does not cover every narration sentence exactly once")
        for i, claim in enumerate(claims):
            if not isinstance(claim, dict):
                issues.append(f"claim {i+1} is not an object")
                continue
            claim_text = claim.get("text")
            if not isinstance(claim_text, str) or not claim_text.strip():
                issues.append(f"claim {i+1} has no text")
            sids = claim.get("source_ids") or []
            fids = claim.get("fact_ids") or []
            if not isinstance(sids, list):
                issues.append(f"claim {i+1} source_ids must be a list")
                sids = []
            if not isinstance(fids, list):
                issues.append(f"claim {i+1} fact_ids must be a list")
                fids = []
            if any(not isinstance(value, str) for value in sids):
                issues.append(f"claim {i+1} source_ids must contain strings")
                sids = []
            if any(not isinstance(value, str) for value in fids):
                issues.append(f"claim {i+1} fact_ids must contain strings")
                fids = []
            if not sids and not fids:
                issues.append(f"claim {i+1} has no evidence")
            if not _valid_ids(sids, source_ids):
                issues.append(f"claim {i+1} references an unknown source")
            if not _valid_ids(fids, fact_ids):
                issues.append(f"claim {i+1} references an unknown fact")
            evidence = claim.get("evidence") or []
            if not isinstance(evidence, list):
                issues.append(f"claim {i+1} evidence must be a list")
                evidence = []
            if not evidence:
                issues.append(f"claim {i+1} has no exact source quotation")
            for evidence_item in evidence:
                if not isinstance(evidence_item, dict):
                    issues.append(f"claim {i+1} evidence item is not an object")
                    continue
                evidence_source = evidence_item.get("source_id")
                quote = evidence_item.get("quote")
                if not isinstance(evidence_source, str):
                    issues.append(f"claim {i+1} evidence source ID must be a string")
                    continue
                if evidence_source not in source_ids:
                    issues.append(f"claim {i+1} evidence references an unknown source")
                    continue
                if evidence_source not in sids:
                    issues.append(f"claim {i+1} evidence source is missing from source_ids")
                if not isinstance(quote, str) or len(quote.strip()) < 8:
                    issues.append(f"claim {i+1} has an invalid evidence quotation")
                    continue
                if quote.strip().lower() not in str(source_texts.get(evidence_source, "")).lower():
                    issues.append(f"claim {i+1} quotation is not present in its cited source")

    score = max(0.0, 1.0 - 0.15 * len(issues))
    return QAResult(not issues, issues, score)
