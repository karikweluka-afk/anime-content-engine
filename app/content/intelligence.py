import json
import re
from dataclasses import dataclass, asdict
from typing import Any

from app.database.database import connect


@dataclass(frozen=True)
class Angle:
    kind: str
    score: float
    reason: str


class ContentIntelligence:
    """Deterministic release classifier.

    It deliberately does not invent plot facts. It scores angles only from
    release metadata and collected source text, making the result auditable.
    An optional LLM classifier can be layered on later without changing the
    persisted contract.
    """

    KEYWORDS = {
        "revelation": ["reveals", "reveal", "revealed", "secret", "identity", "truth", "unmasked", "confirmed", "origin", "twist", "betrayal", "traitor"],
        "fight": ["fight", "battle", "clash", "vs", "versus", "duel", "attacks", "defeats", "defeated", "combat", "war"],
        "power_up": ["awakening", "awakened", "power-up", "power up", "new power", "transformation", "form", "technique", "ability", "upgrade"],
        "death": ["dies", "death", "killed", "kills", "dead", "sacrifice", "fatal"],
        "character": ["returns", "backstory", "past", "flashback", "relationship", "character", "joins", "leaves", "betrays"],
        "lore": ["lore", "history", "origin", "world", "clan", "ancient", "myth", "prophecy", "explained"],
    }

    def __init__(self, minimum_signal=0.25):
        self.minimum_signal = minimum_signal

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return set(re.findall(r"[a-z0-9+\-']+", text.lower()))

    def classify_text(self, text: str) -> list[Angle]:
        text = text or ""
        lower = text.lower()
        tokens = self._tokens(text)
        results = []
        for kind, phrases in self.KEYWORDS.items():
            hits = []
            for phrase in phrases:
                p = phrase.lower()
                if " " in p or "-" in p:
                    if p in lower:
                        hits.append(phrase)
                elif p in tokens:
                    hits.append(phrase)
            if hits:
                # Saturating score prevents long articles from winning merely
                # because they contain more repeated words.
                score = min(1.0, 0.25 + 0.18 * len(set(hits)))
                results.append(Angle(kind, round(score, 3), "matched: " + ", ".join(hits[:4])))
        return sorted(results, key=lambda a: (-a.score, a.kind))

    def analyze_event(self, event_id: str) -> dict[str, Any]:
        with connect() as conn:
            event = conn.execute("SELECT * FROM release_events WHERE id=?", (event_id,)).fetchone()
            if not event:
                raise KeyError(event_id)
            sources = conn.execute(
                """SELECT s.title,s.raw_text,s.url FROM sources s
                   JOIN release_event_sources r ON r.source_id=s.id
                   WHERE r.release_event_id=?""", (event_id,)
            ).fetchall()

        meta = json.loads(event["metadata_json"] or "{}")
        text_parts = [event["title"] or "", event["event_type"] or "", meta.get("summary", "")]
        for source in sources:
            text_parts.extend([source["title"] or "", source["raw_text"] or ""])
        angles = self.classify_text("\n".join(text_parts))

        # The release type itself supplies a small deterministic prior.
        if event["event_type"] in {"new_chapter", "new_episode"}:
            angles.append(Angle("recap", 0.55, "new release event"))
        if not angles:
            angles = [Angle("recap", 0.40, "no strong event signal")]

        # Prefer a focused angle only when it clears the signal threshold.
        focused = [a for a in angles if a.kind != "recap" and a.score >= self.minimum_signal]
        primary = max(focused, key=lambda a: a.score) if focused else Angle("recap", 0.40, "fallback recap")
        spoiler = 3 if primary.kind in {"revelation", "death", "power_up"} else 2 if focused else 1
        return {
            "release_event_id": event_id,
            "primary_angle": primary.kind,
            "spoiler_level": spoiler,
            "angles": [asdict(a) for a in sorted(angles, key=lambda x: (-x.score, x.kind))],
            "source_count": len(sources),
            "confidence": min(1.0, 0.35 + 0.10 * len(sources) + (0.15 if focused else 0.0)),
        }

    def persist(self, analysis: dict[str, Any]) -> None:
        with connect() as conn:
            conn.execute(
                """INSERT INTO content_intelligence
                   (release_event_id, primary_angle, spoiler_level, confidence, analysis_json, updated_at)
                   VALUES (?,?,?,?,?,datetime('now'))
                   ON CONFLICT(release_event_id) DO UPDATE SET
                     primary_angle=excluded.primary_angle,
                     spoiler_level=excluded.spoiler_level,
                     confidence=excluded.confidence,
                     analysis_json=excluded.analysis_json,
                     updated_at=excluded.updated_at""",
                (analysis["release_event_id"], analysis["primary_angle"], analysis["spoiler_level"],
                 analysis["confidence"], json.dumps(analysis, sort_keys=True)),
            )

    def analyze_and_persist(self, event_id: str) -> dict[str, Any]:
        result = self.analyze_event(event_id)
        self.persist(result)
        return result

    def get(self, event_id: str):
        with connect() as conn:
            row = conn.execute("SELECT * FROM content_intelligence WHERE release_event_id=?", (event_id,)).fetchone()
        if not row:
            return None
        return dict(row)
