import hashlib
import json
import os
import uuid
from dataclasses import dataclass

from app.database.database import connect
from app.research.store import EventStore
from app.content.intelligence import ContentIntelligence


@dataclass(frozen=True)
class StrategySignal:
    key: str
    label: str
    score: float
    action: str
    sample_count: int
    confidence: float = 0.0


class FeedbackPolicy:
    """Deterministic exploration/exploitation policy for content priorities.

    Feedback is advisory: it changes scheduling priority and candidate ordering,
    but never silently deletes a newly detected release. Exploration is selected
    with a stable hash so restarts cannot change the decision randomly.
    """

    DEFAULT_EXPLORATION_RATE = 0.25
    DEFAULT_BOOST = 0.20
    DEFAULT_PENALTY = 0.15
    DEFAULT_MIN_CONFIDENCE = 0.25

    def __init__(self):
        self.exploration_rate = min(1.0, max(0.0, float(os.getenv("FEEDBACK_EXPLORATION_RATE", self.DEFAULT_EXPLORATION_RATE))))
        self.max_boost = max(0.0, float(os.getenv("FEEDBACK_MAX_BOOST", self.DEFAULT_BOOST)))
        self.max_penalty = max(0.0, float(os.getenv("FEEDBACK_MAX_PENALTY", self.DEFAULT_PENALTY)))
        self.min_confidence = min(1.0, max(0.0, float(os.getenv("FEEDBACK_MIN_CONFIDENCE", self.DEFAULT_MIN_CONFIDENCE))))

    @staticmethod
    def _stable_fraction(value: str) -> float:
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big") / float(2**64)

    def is_exploration(self, event_id: str) -> bool:
        return self._stable_fraction(event_id) < self.exploration_rate

    def _signals(self):
        with connect() as conn:
            rows = conn.execute(
                "SELECT strategy_type,strategy_key,label,action,score,sample_count,confidence FROM feedback_recommendations"
            ).fetchall()
        return {r["strategy_key"]: StrategySignal(r["strategy_key"], r["label"], float(r["score"]), r["action"], int(r["sample_count"]), float(r["confidence"] or 0)) for r in rows}

    def score_event(self, event: dict) -> dict:
        meta = json.loads(event.get("metadata_json") or "{}")
        medium = meta.get("medium") or "unknown"
        item_type = "episode_summary" if medium == "anime" else "chapter_summary" if medium == "manga" else "short"
        keys = [
            ("format:" + item_type, 0.25),
            ("medium:" + medium, 0.15),
            ("series:" + (meta.get("series_title") or "unknown"), 0.60),
        ]
        signals = self._signals()
        weighted_adjustment = 0.0
        weight_total = 0.0
        used = []
        for key, weight in keys:
            signal = signals.get(key)
            if not signal or signal.sample_count <= 0 or signal.confidence < self.min_confidence:
                continue
            # Recommendation score already includes confidence from FeedbackEngine.
            if signal.action == "increase_exposure":
                delta = min(self.max_boost, max(0.0, signal.score - 1.0))
            elif signal.action == "reduce_exposure":
                delta = -min(self.max_penalty, max(0.0, 1.0 - signal.score))
            else:
                delta = 0.0
            weighted_adjustment += weight * delta
            weight_total += weight
            used.append({"key": key, "action": signal.action, "score": signal.score, "samples": signal.sample_count})
        adjustment = weighted_adjustment / weight_total if weight_total else 0.0
        exploration = self.is_exploration(str(event["id"]))
        # Exploration candidates receive a neutral priority floor rather than a
        # boost. This guarantees exploitation cannot completely crowd them out.
        return {
            "adjustment": adjustment,
            "exploration": exploration,
            "signals": used,
            "strategy_keys": [k for k, _ in keys],
        }


class ContentPlanner:
    def __init__(self, store=None, policy=None, intelligence=None):
        self.store = store or EventStore()
        self.policy = policy or FeedbackPolicy()
        self.intelligence = intelligence or ContentIntelligence()

    def rank_recent(self, limit=50):
        events = self.store.recent(limit)
        ranked = []
        for event in events:
            meta = json.loads(event.get("metadata_json") or "{}")
            medium = meta.get("medium")
            if medium not in {"anime", "manga"}:
                continue
            policy = self.policy.score_event(event)
            if not self.store.is_publishable_release(event["id"]):
                continue
            intelligence = self.intelligence.analyze_event(event["id"])
            base = 95 if medium == "anime" else 100
            angle_bonus = {"revelation": 4, "death": 4, "fight": 3, "power_up": 3, "character": 2, "lore": 1}.get(intelligence["primary_angle"], 0)
            priority = int(round(base + policy["adjustment"] * 20 + angle_bonus))
            if policy["exploration"]:
                priority = max(priority, 90)
            ranked.append({**event, "priority": max(1, min(100, priority)), "feedback": policy, "intelligence": intelligence})
        # Higher priority first; stable ID tie-breaker makes ordering restart-safe.
        return sorted(ranked, key=lambda x: (-x["priority"], str(x["id"])))

    def plan_recent(self, limit=50):
        created = []
        for event in self.rank_recent(limit):
            meta = json.loads(event["metadata_json"])
            medium = meta.get("medium")
            intelligence = event["intelligence"]
            self.intelligence.persist(intelligence)
            primary_angle = intelligence["primary_angle"]
            # Preserve the complete recap, then create up to two separate
            # focused Shorts only when source evidence strongly supports them.
            recap_type = "episode_summary" if medium == "anime" else "chapter_summary"
            angle_candidates = [
                item for item in intelligence.get("angles", [])
                if item.get("kind") in {"revelation", "fight", "power_up", "death", "character", "lore"}
                and float(item.get("score", 0)) >= 0.60
            ]
            if primary_angle in {"revelation", "fight", "power_up", "death", "character", "lore"} and not any(
                item.get("kind") == primary_angle for item in angle_candidates
            ):
                angle_candidates.append({"kind": primary_angle, "score": 0.0})
            angle_candidates.sort(key=lambda item: (-float(item.get("score", 0)), item.get("kind", "")))
            angle_candidates = angle_candidates[:2 if intelligence.get("confidence", 0) >= 0.5 else 1]
            item_specs = [(recap_type, "recap")] + [
                ("big_moment", item["kind"]) for item in angle_candidates
            ]
            for item_type, content_angle in item_specs:
                with connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    existing = conn.execute(
                        "SELECT metadata_json FROM content_items WHERE source_event_id=? AND type=?",
                        (event["id"], item_type),
                    ).fetchall()
                    if item_type == "big_moment":
                        already_exists = any(
                            json.loads(row["metadata_json"] or "{}").get("content_angle") == content_angle
                            for row in existing
                        )
                    else:
                        already_exists = bool(existing)
                    if already_exists:
                        conn.execute("COMMIT")
                        continue
                    item_id = str(uuid.uuid4())
                    item_meta = dict(meta)
                    item_meta["feedback"] = event["feedback"]
                    item_meta["feedback_priority"] = event["priority"]
                    item_meta["exploration"] = bool(event["feedback"]["exploration"])
                    item_meta["content_intelligence"] = intelligence
                    item_meta["content_angle"] = content_angle
                    item_meta["content_format"] = item_type
                    title = event["title"]
                    spoiler_level = intelligence["spoiler_level"] if item_type != "big_moment" else (
                        3 if content_angle in {"revelation", "death", "power_up"}
                        else 2 if content_angle in {"fight", "character", "lore"} else 1
                    )
                    if item_type == "big_moment":
                        prefixes = {
                            "fight": "Fight Breakdown",
                            "character": "Character Focus",
                            "revelation": "Major Revelation",
                            "power_up": "Power-Up Breakdown",
                            "death": "Major Story Moment",
                            "lore": "Lore Explained",
                        }
                        title = f"{prefixes.get(content_angle, 'Anime Moment')}: {title}"
                    conn.execute(
                        """insert into content_items
                        (id,type,title,status,priority,source_event_id,spoiler_level,metadata_json,created_at,updated_at)
                        values (?,?,?,?,?,?,?,?,datetime('now'),datetime('now'))""",
                        (item_id, item_type, title, "planned", event["priority"], event["id"], int(spoiler_level), json.dumps(item_meta, sort_keys=True)),
                    )
                    created.append(item_id)
                    conn.execute("COMMIT")
        return created
