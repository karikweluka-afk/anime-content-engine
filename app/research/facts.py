import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from app.database.database import connect


@dataclass
class Evidence:
    source_id: str
    claim: str
    quote: str | None = None
    url: str | None = None
    confidence: float = 0.0
    metadata: dict = field(default_factory=dict)


@dataclass
class Fact:
    subject: str
    predicate: str
    object: str
    confidence: float
    evidence: list[Evidence] = field(default_factory=list)


class FactStore:
    def add(self, fact: Fact) -> str:
        fact_id = str(uuid.uuid4())
        evidence = [
            {
                "source_id": e.source_id,
                "claim": e.claim,
                "quote": e.quote,
                "url": e.url,
                "confidence": e.confidence,
                "metadata": e.metadata,
            }
            for e in fact.evidence
        ]
        with connect() as conn:
            conn.execute(
                """INSERT INTO facts
                (id,source_id,subject,predicate,object,confidence,evidence_json,created_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                (
                    fact_id,
                    fact.evidence[0].source_id if fact.evidence else None,
                    fact.subject,
                    fact.predicate,
                    fact.object,
                    fact.confidence,
                    json.dumps(evidence),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return fact_id

    def for_subject(self, subject: str):
        with connect() as conn:
            rows = conn.execute(
                "SELECT * FROM facts WHERE subject=? ORDER BY confidence DESC",
                (subject,),
            ).fetchall()
        return [dict(r) for r in rows]
