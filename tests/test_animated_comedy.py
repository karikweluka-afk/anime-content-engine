from decimal import Decimal

import pytest

from app.animation.comedy_series import AnimationBudget, AnimationSeriesLock, DEFAULT_STORY, FreeOnlyRouter, episode_prompt, load_story, score_episode
from app.production.engine import _scene_prompt_for_shot


def test_budget_is_zero_until_a_settled_payout_is_recorded(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    state = budget.snapshot()
    assert state["monetized"] is False
    assert Decimal(state["available_usd"]) == 0

def test_payout_is_not_counted_without_operator_attestation_or_evidence(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    with pytest.raises(ValueError, match="operator confirmation"):
        budget.record_attested_payout(
            "100", source="YouTube", reference="payout-unconfirmed",
            evidence_reference="statement-row", operator_confirmed=False,
        )
    with pytest.raises(ValueError, match="evidence reference"):
        budget.record_attested_payout(
            "100", source="YouTube", reference="payout-no-evidence",
            evidence_reference="", operator_confirmed=True,
        )
    assert budget.snapshot()["monetized"] is False
    assert budget.snapshot()["payout_verification_mode"] == "manual_operator_attestation_only"
    assert budget.snapshot()["paid_generation_enabled"] is False


def test_budget_ceiling_is_exactly_thirty_percent_of_verified_payout(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    budget.record_attested_payout("100.00", source="YouTube", reference="payout-001", evidence_reference="statement-row-001", operator_confirmed=True)
    state = budget.snapshot()
    assert Decimal(state["spend_ceiling_usd"]) == Decimal("30.00")
    assert Decimal(state["available_usd"]) == Decimal("30.00")


def test_budget_refuses_to_reserve_before_monetization(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    with pytest.raises(RuntimeError, match="no attested settled payout"):
        budget.reserve("0.50", purpose="test generation")


def test_reservations_cannot_exceed_thirty_percent_cap(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    budget.record_attested_payout("10", source="YouTube", reference="payout-002", evidence_reference="statement-row-002", operator_confirmed=True)
    budget.reserve("3.00", purpose="generation one")
    with pytest.raises(RuntimeError, match="30% earnings cap"):
        budget.reserve("0.01", purpose="generation two")


def test_settlement_cannot_exceed_reserved_amount(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    budget.record_attested_payout("100", source="YouTube", reference="payout-003", evidence_reference="statement-row-003", operator_confirmed=True)
    reservation = budget.reserve("2.00", purpose="generation")
    with pytest.raises(RuntimeError, match="exceeded its reservation"):
        budget.settle(reservation, "2.01")


def test_duplicate_payout_reference_is_rejected(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    budget.record_attested_payout("100", source="YouTube", reference="same-ref", evidence_reference="statement-row-004", operator_confirmed=True)
    with pytest.raises(Exception):
        budget.record_attested_payout("100", source="YouTube", reference="same-ref", evidence_reference="statement-row-004", operator_confirmed=True)


def test_refund_releases_the_original_utc_day_reservation(tmp_path, monkeypatch):
    import sqlite3
    import app.animation.comedy_series as series
    path = tmp_path / "finance.sqlite3"
    monkeypatch.setattr(series, "FINANCE_DB", path)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE free_provider_daily_usage(
            provider_id TEXT NOT NULL, utc_day TEXT NOT NULL, requests INTEGER NOT NULL,
            PRIMARY KEY(provider_id, utc_day)
        )""")
        db.execute("INSERT INTO free_provider_daily_usage VALUES(?,?,?)",
                   ("remote", "2026-12-12", 1))
        db.execute("INSERT INTO free_provider_daily_usage VALUES(?,?,?)",
                   ("remote", "2026-12-13", 2))
    router = FreeOnlyRouter.__new__(FreeOnlyRouter)
    router._refund_daily_call("remote", "2026-12-12")
    with sqlite3.connect(path) as db:
        rows = dict(db.execute(
            "SELECT utc_day,requests FROM free_provider_daily_usage WHERE provider_id='remote'"
        ))
    assert rows == {"2026-12-12": 0, "2026-12-13": 2}


def test_story_bible_is_dark_undead_and_gamer_driven():
    assert DEFAULT_STORY["series_title"] == "DEAD SERVER"
    prompt = episode_prompt(DEFAULT_STORY)
    assert "Ruin" in prompt
    assert "undead" in prompt.lower()
    assert "RPG" in prompt
    assert "white-and-gold holy knights" in prompt.lower()
    assert "princess" in prompt.lower()
    assert "black comedy" in prompt.lower()
    assert "The Divine Administrator" in prompt
    assert "Vex" in prompt
    assert "no cute" in prompt.lower()
    assert "open_threads" in prompt


def test_creative_gate_requires_dark_tone_black_comedy_and_continuity():
    episode = {
        "title": "The Princess, the Paladin and the Loot",
        "narration": (
            "The white-and-gold Holy Order stormed Ruin's black fortress to rescue a princess. "
            "The Radiant Champion raised his golden sword and shouted that Divine Smite would purge the undead. "
            "The Champion shouted, 'By divine authority, surrender your treasure!' Ruin replied, 'Divine authority? Does it cover the gate repairs?' "
            "Ruin answered with necromancy, Bone Armour and a very practical question: who was paying for the broken gate? "
            "The princess was already in the treasury, stealing the legendary crown. "
            "The Grand Inquisitor called the invasion a sacred mission, though the knights had arrived for the relic and its resale value. "
            "Ruin used Soul Drain to disable the Champion, then stole his enchanted sword. "
            "The princess escaped with the crown, leaving the Holy Order an invoice for the castle repairs. "
            "Ruin declared the rescue a success because the knights had delivered premium loot directly to his doorstep."
        ),
        "scenes": [
            {"action": "White-and-gold holy knights storm the black fortress", "dialogue": "By divine authority, surrender your treasure!", "visual_prompt": "white gold silver holy paladins with radiant Divine Smite attack black skeletal undead fortress, violet soul fire, 9:16",
             "animation": {"background":"castle","characters":[{"name":"Ruin","action":"cast","position":"left"},{"name":"Radiant Champion","action":"talk","position":"right"}],"effects":["necromancy","holy","radiant"]}},
            {"action": "Ruin counters with necromancy and Bone Armour", "dialogue": "Divine authority? Does it cover the gate repairs?", "visual_prompt": "creepy skeletal warlord in corroded black armor, violet necromancy and cold blue soul flame against white gold paladin",
             "animation": {"background":"battlefield","characters":[{"name":"Ruin","action":"talk","position":"left"},{"name":"Radiant Champion","action":"attack","position":"right"}],"effects":["necromancy","soul","decay"]}},
            {"action": "The princess escapes while Ruin steals the golden sword", "visual_prompt": "white ivory gold princess leaving dark gothic treasure vault, skeletal undead king steals radiant golden sword, black violet bone palette",
             "animation": {"background":"treasury","characters":[{"name":"Princess","action":"run","position":"right"},{"name":"Ruin","action":"victory","position":"left"}],"effects":["loot","holy"]}},
        ],
        "character_beats": {
            "Ruin": "greedily steals the Champion's sword and treasure",
            "The Grand Inquisitor": "calls a profitable relic theft a sacred mission",
            "The Radiant Champion": "prioritises heroic reputation over the princess",
            "The Princess": "steals the crown and escapes without being rescued",
        },
        "continuity_update": {"open_threads": ["Will the Holy Order demand compensation for its stolen sword?"]},
        "comedy_score": 9, "clarity_score": 9, "originality_score": 9,
    }
    result = score_episode(episode)
    assert result["passed"] is True
    assert result["checks"]["dark_tone_present"] is True
    assert result["checks"]["black_comedy_present"] is True
    assert result["checks"]["lead_is_villainous"] is True
    slow_opening = dict(episode)
    slow_opening["narration"] = "Welcome back to the channel. " + episode["narration"]
    slow_result = score_episode(slow_opening)
    assert slow_result["checks"]["opening_narration_hook"] is False
    assert slow_result["passed"] is False


def test_cheerful_episode_fails_dark_tone_gate():
    episode = {
        "title": "A Happy Quest",
        "narration": "Ruin the skeleton found a quest and helped a friend. But then they laughed and danced.",
        "scenes": [{"action": "hello"}, {"action": "dance"}, {"action": "celebrate"}],
        "character_beats": {"Ruin": "helps a friend", "Byte": "laughs"},
        "continuity_update": {"open_threads": ["A new quest"]},
        "comedy_score": 10, "clarity_score": 10, "originality_score": 10,
    }
    result = score_episode(episode)
    assert result["passed"] is False
    assert result["checks"]["dark_tone_present"] is False
    assert result["checks"]["black_comedy_present"] is False



def test_each_render_shot_maps_to_a_specific_episode_scene():
    scenes = ["Ruin wakes beneath the ruined spawn point", "Vex raids the NPC settlement", "The Administrator deletes the quest"]
    assert _scene_prompt_for_shot(scenes, 0, 3) == scenes[0]
    assert _scene_prompt_for_shot(scenes, 1, 3) == scenes[1]
    assert _scene_prompt_for_shot(scenes, 2, 3) == scenes[2]


def test_scene_prompt_mapping_scales_when_render_plan_has_more_shots():
    scenes = ["opening", "conflict", "reversal"]
    assert [_scene_prompt_for_shot(scenes, i, 6) for i in range(6)] == [
        "opening", "opening", "conflict", "conflict", "reversal", "reversal"
    ]


def test_scene_prompt_mapping_rejects_invalid_shot_index():
    with pytest.raises(ValueError, match="Invalid visual shot index/count"):
        _scene_prompt_for_shot(["opening"], 1, 1)


def test_quality_gate_rejects_missing_visual_prompts_even_when_story_scores_well():
    episode = {
        "title": "The Cost of a Reset",
        "narration": (
            "Ruin, an undead skeleton, entered the abandoned raid dungeon to recover a memory shard. "
            "The Administrator changed the quest and charged a memory for every respawn. "
            "Morrow warned him the NPCs remembered each reset. Vex arrived to farm the remaining inhabitants. "
            "Ruin could escape with the shard, but instead he used a broken cooldown to trap Vex. "
            "The Administrator issued a policy notice that maintenance did not cover suffering. "
            "Ruin saved Morrow, but the shard revealed his account was still active."
        ),
        "scenes": [
            {"action": "Ruin wakes", "visual_prompt": "undead warrior in a ruined dungeon"},
            {"action": "Vex attacks", "visual_prompt": ""},
            {"action": "Ruin traps Vex", "visual_prompt": "corrupted raid arena"},
        ],
        "character_beats": {"Ruin": "risks his life to save Morrow", "Vex": "is trapped"},
        "continuity_update": {"open_threads": ["Why is Ruin's account active?"]},
        "comedy_score": 9, "clarity_score": 9, "originality_score": 9,
    }
    result = score_episode(episode)
    assert result["passed"] is False
    assert result["checks"]["scene_visuals_present"] is False


def test_quality_gate_rejects_non_object_and_invalid_self_ratings():
    assert score_episode(None)["passed"] is False
    episode = {
        "title": "Broken Billing", "narration": "Ruin the undead skeleton fought a raid boss.",
        "scenes": [{"action": "a"}, {"action": "b"}, {"action": "c"}],
        "character_beats": {"Ruin": "saves Morrow", "Vex": "attacks"},
        "continuity_update": {"open_threads": ["active account"]},
        "comedy_score": "not-a-number", "clarity_score": 9, "originality_score": 9,
    }
    result = score_episode(episode)
    assert result["passed"] is False
    assert result["checks"]["self_ratings_valid"] is False

def test_story_bible_enforces_faction_palettes_and_classic_fantasy_tropes():
    bible = DEFAULT_STORY
    holy = bible["visual_identity"]["holy_order"].lower()
    undead = bible["visual_identity"]["undead"].lower()
    assert all(color in holy for color in ("white", "silver", "gold"))
    assert all(color in undead for color in ("black", "violet", "green", "bone"))
    assert "princess" in " ".join(bible["recurring_story_tropes"]).lower()
    assert "loot" in " ".join(bible["recurring_story_tropes"]).lower()
    assert "not secretly a hero" in " ".join(bible["world_rules"]).lower()


def test_episode_quality_gate_requires_holy_undead_visual_contrast_and_satire():
    episode = {
        "title": "The Sacred Ransom",
        "narration": (
            "The white-and-gold Holy Order entered Ruin's black dungeon to rescue a princess. "
            "The paladins used Divine Smite and a Sacred Barrier while Ruin answered with necromancy and Soul Drain. "
            "The knights shouted, 'We have come to save the princess!' Ruin asked, 'Then why are you stealing my crown?' "
            "The Grand Inquisitor called the raid a holy mission, but demanded a tithe before saving anyone. "
            "Ruin ignored the sermon, stole their relic and sent an invoice for the broken crypt gate. "
            "The princess had already escaped with the treasure, leaving both factions arguing over the ransom. "
            "The champion blamed her for damaging the Church's reputation while Morrow itemised every broken stone."
        ),
        "scenes": [
            {"action": "holy knights attack", "dialogue": "We have come to save the princess!", "visual_prompt": "white gold silver paladins, radiant holy light against black undead",
             "animation": {"background":"dungeon","characters":[{"name":"Ruin","action":"cast","position":"left"},{"name":"Holy Knight","action":"talk","position":"right"}],"effects":["holy","necromancy"]}},
            {"action": "Ruin uses necromancy", "dialogue": "Then why are you stealing my crown?", "visual_prompt": "skeletal undead in black armor, violet and sickly green soul fire",
             "animation": {"background":"crypt","characters":[{"name":"Ruin","action":"talk","position":"left"},{"name":"Holy Knight","action":"attack","position":"right"}],"effects":["soul","grave"]}},
            {"action": "princess steals treasure", "visual_prompt": "princess escapes dark dungeon with treasure as white gold knights and black undead fight",
             "animation": {"background":"treasury","characters":[{"name":"Princess","action":"run","position":"right"},{"name":"Ruin","action":"victory","position":"left"}],"effects":["loot"]}},
        ],
        "character_beats": {"Ruin": "steals the relic", "Grand Inquisitor": "demands a tithe"},
        "continuity_update": {"open_threads": ["Who owns the stolen relic?"]},
        "comedy_score": 9, "clarity_score": 9, "originality_score": 9,
    }
    result = score_episode(episode)
    assert result["passed"] is True
    for key in ("holy_order_present", "holy_vs_undead_conflict", "visual_faction_contrast",
                "distinct_faction_abilities", "classic_fantasy_trope", "satirical_hypocrisy_present"):
        assert result["checks"][key] is True


def test_payout_input_requires_non_empty_source_and_reference(tmp_path):
    budget = AnimationBudget(tmp_path / "finance.sqlite3")
    with pytest.raises(ValueError, match="source"):
        budget.record_attested_payout("10", source=None, reference="ref-1", evidence_reference="statement-row-005", operator_confirmed=True)
    with pytest.raises(ValueError, match="purpose"):
        budget.reserve("1", purpose=" ")


def test_series_lock_prevents_parallel_duplicate_episode_generation(tmp_path):
    path = tmp_path / "finance.sqlite3"
    first = AnimationSeriesLock(path)
    second = AnimationSeriesLock(path)
    first.acquire()
    try:
        with pytest.raises(RuntimeError, match="already being generated"):
            second.acquire()
    finally:
        first.release()
    second.acquire()
    second.release()


def test_remote_free_provider_requires_explicit_confirmation(monkeypatch, tmp_path):
    import json
    import app.animation.comedy_series as series
    monkeypatch.setattr(series, "FINANCE_DB", tmp_path / "finance.sqlite3")
    monkeypatch.delenv("TEST_FREE_CONFIRM", raising=False)

    class Registry:
        def __init__(self):
            self.reservations = 0
        def available(self, capability, commercial_only=True):
            return [{"id":"remote-free","adapter":"groq","license_status":"commercial_ok",
                     "metadata_json":json.dumps({"cost_tier":"free","free_tier_confirmation_env":"TEST_FREE_CONFIRM"})}]
        def reserve(self, *args, **kwargs):
            self.reservations += 1
            return "reservation-1"

    class Adapter:
        async def execute(self, capability, payload):
            raise AssertionError("unconfirmed provider must never be called")

    class Router:
        def __init__(self):
            self.registry = Registry()
            self.adapters = {"remote-free": Adapter()}

    router = Router()
    with pytest.raises(Exception, match="No explicitly free"):
        import asyncio
        asyncio.run(FreeOnlyRouter(router).execute("text_generation", {"prompt":"test"}))
    assert router.registry.reservations == 0


def test_ambiguous_free_provider_failure_keeps_quota_reserved(monkeypatch, tmp_path):
    import json
    import app.animation.comedy_series as series
    monkeypatch.setattr(series, "FINANCE_DB", tmp_path / "finance.sqlite3")
    monkeypatch.setenv("TEST_FREE_CONFIRM", "1")

    class Registry:
        def __init__(self):
            self.refunds = 0
            self.finalized = []
        def available(self, capability, commercial_only=True):
            return [{"id":"remote-free","adapter":"groq","license_status":"commercial_ok",
                     "metadata_json":json.dumps({"cost_tier":"free","free_tier_confirmation_env":"TEST_FREE_CONFIRM"})}]
        def reserve(self, *args, **kwargs): return "reservation-1"
        def refund(self, *args, **kwargs): self.refunds += 1
        def finalize_usage(self, reservation, **kwargs): self.finalized.append(kwargs)
        def mark_failure(self, *args, **kwargs): pass

    class Adapter:
        async def execute(self, capability, payload):
            raise TimeoutError("request may have reached provider")

    class Router:
        def __init__(self):
            self.registry = Registry()
            self.adapters = {"remote-free": Adapter()}

    router = Router()
    with pytest.raises(Exception, match="No explicitly free"):
        import asyncio
        asyncio.run(FreeOnlyRouter(router).execute("text_generation", {"prompt":"test"}))
    assert router.registry.refunds == 0
    assert router.registry.finalized[0]["actual"] == 1


def test_free_provider_daily_cap_is_atomic(monkeypatch, tmp_path):
    import app.animation.comedy_series as series
    monkeypatch.setattr(series, "FINANCE_DB", tmp_path / "finance.sqlite3")
    monkeypatch.setenv("FREE_PROVIDER_DAILY_REQUEST_LIMIT", "1")
    class Router:
        registry = object()
    adapter = FreeOnlyRouter(Router())
    reservation_day = adapter._reserve_daily_call("provider-a")
    assert reservation_day
    assert adapter._reserve_daily_call("provider-a") is False
    adapter._refund_daily_call("provider-a", reservation_day)
    assert adapter._reserve_daily_call("provider-a")


def test_legacy_dead_server_story_migrates_to_approved_fantasy_canon(tmp_path):
    import json
    path = tmp_path / "animated_comedy_story.json"
    path.write_text(json.dumps({
        "series_title": "DEAD SERVER",
        "characters": [{"name": "Ruin"}],
        "premise": "The old abandoned MMORPG server premise.",
        "continuity": {"episode_number": 4, "open_threads": ["old thread"]},
    }), encoding="utf-8")
    story = load_story(path)
    assert story["story_version"] == 2
    assert "Holy Order" in story["premise"]
    assert story["continuity"]["episode_number"] == 4


def test_legacy_unverified_earnings_do_not_create_animation_budget(tmp_path):
    import sqlite3
    path = tmp_path / "legacy-finance.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE earnings(
            id TEXT PRIMARY KEY, amount_usd TEXT NOT NULL, source TEXT NOT NULL,
            reference TEXT NOT NULL UNIQUE, verified_at TEXT NOT NULL
        )""")
        db.execute("INSERT INTO earnings VALUES(?,?,?,?,?)",
                   ("legacy-1", "1000.00", "YouTube", "old-ref", "2026-01-01T00:00:00+00:00"))
    budget = AnimationBudget(path)
    state = budget.snapshot()
    assert state["monetized"] is False
    assert Decimal(state["spend_ceiling_usd"]) == Decimal("0.00")


def test_completed_episode_recovers_story_continuity_after_crash(tmp_path, monkeypatch):
    import json
    from app.database import database
    from app.database.database import initialize
    from app.animation.episode_store import recover_completed_episode

    db_path = tmp_path / "engine.sqlite3"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    initialize(db_path)
    video = tmp_path / "already-rendered.mp4"
    video.write_bytes(b"completed-video-placeholder")
    story_path = tmp_path / "story.json"
    monkeypatch.setenv("ANIMATION_STORY_BIBLE", str(story_path))
    story = json.loads(json.dumps(DEFAULT_STORY))
    story["continuity"]["episode_number"] = 0
    episode = {
        "title": "The Stolen Crown", "logline": "The princess stole the relic.",
        "continuity_update": {"previous_recap": "The princess escaped.", "open_threads": ["Find the crown"]},
    }
    metadata = {
        "title": episode["title"], "episode": episode,
        "episode_number": 1, "production": {"state": "rendered", "video_path": str(video), "qa": {"ok": True}},
    }
    with database.connect() as db:
        db.execute(
            """INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("animated-comedy-00001", "animated_comedy_short", episode["title"], "ready_to_publish",
             75, 0, json.dumps(metadata), "2026-01-01", "2026-01-01"),
        )
    recovered = recover_completed_episode(
        "animated-comedy-00001", story, 1, AnimationBudget(tmp_path / "finance.sqlite3")
    )
    assert recovered["recovered_existing"] is True
    saved = json.loads(story_path.read_text(encoding="utf-8"))
    assert saved["continuity"]["episode_number"] == 1
    assert saved["continuity"]["previous_recap"] == "The princess escaped."


def test_published_episode_is_never_regenerated_when_manifest_is_missing(tmp_path, monkeypatch):
    import json
    from app.database import database
    from app.database.database import initialize
    from app.animation.episode_store import recover_completed_episode

    db_path = tmp_path / "published.sqlite3"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    initialize(db_path)
    with database.connect() as db:
        db.execute(
            """INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("animated-comedy-00002", "animated_comedy_short", "Already Published", "published",
             75, 0, json.dumps({"title":"Already Published"}), "2026-01-01", "2026-01-01"),
        )
    story = json.loads(json.dumps(DEFAULT_STORY))
    with pytest.raises(RuntimeError, match="already published"):
        recover_completed_episode(
            "animated-comedy-00002", story, 2, AnimationBudget(tmp_path / "finance.sqlite3")
        )


@pytest.mark.asyncio
async def test_animated_episode_can_be_scheduled_after_ypp_approval_without_a_payout(monkeypatch, tmp_path):
    from app.queue.queue import JobQueue
    from app.workflow.handlers import Workflow
    from app.animation import comedy_series
    budget_class = comedy_series.AnimationBudget
    monkeypatch.setattr(comedy_series, "AnimationBudget", lambda: budget_class(tmp_path / "finance.sqlite3"))
    monkeypatch.setenv("ANIMATED_SHORTS_ENABLED", "1")
    monkeypatch.setenv("YOUTUBE_MONETIZATION_SUBSCRIBERS", "1000")
    monkeypatch.setenv("YOUTUBE_QUALIFIED_WATCH_HOURS_365D", "4000")
    monkeypatch.setenv("YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D", "0")
    monkeypatch.setenv("YOUTUBE_YPP_AD_REVENUE_APPROVED", "1")
    monkeypatch.setenv("YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED", "1")
    monkeypatch.setenv("YOUTUBE_MONETIZATION_EVIDENCE", "YouTube Studio Earn approval record")
    queued = {}
    monkeypatch.setattr(
        JobQueue, "enqueue",
        lambda self, *args, **kwargs: (queued.update(kwargs) or "free-episode-job"),
    )
    result = await Workflow.plan_animated_comedy(object(), {"payload": {}})
    assert result["status"] == "queued"
    assert result["job_id"] == "free-episode-job"
    assert queued["compute_class"] == "light"
    assert result["budget"]["monetized"] is False
    assert result["budget"]["paid_generation_enabled"] is False


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_animated_episode_queues_without_ypp_milestones(monkeypatch, tmp_path):
    from app.queue.queue import JobQueue
    from app.workflow.handlers import Workflow
    from app.animation.comedy_series import AnimationBudget
    monkeypatch.setenv("ANIMATED_SHORTS_ENABLED", "1")
    for key in (
        "YOUTUBE_MONETIZATION_SUBSCRIBERS",
        "YOUTUBE_QUALIFIED_WATCH_HOURS_365D",
        "YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D",
        "YOUTUBE_YPP_AD_REVENUE_APPROVED",
        "YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED",
        "YOUTUBE_MONETIZATION_EVIDENCE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        "app.animation.comedy_series.AnimationBudget",
        lambda: AnimationBudget(tmp_path / "finance.sqlite3"),
    )
    monkeypatch.setattr(JobQueue, "enqueue", lambda self, *args, **kwargs: "free-episode-job")
    result = await Workflow.plan_animated_comedy(object(), {"payload": {}})
    assert result["status"] == "queued"
    assert result["job_id"] == "free-episode-job"
    assert result["budget"]["monetized"] is False
    assert result["budget"]["paid_generation_enabled"] is False

def test_free_only_router_cools_down_retryable_provider_failures(tmp_path, monkeypatch):
    import asyncio
    import app.database.database as database
    from app.providers.base import ProviderError
    from app.providers.registry import ProviderRegistry
    from app.providers.router import ResourceRouter
    import app.animation.comedy_series as series

    monkeypatch.setattr(database, "DEFAULT_DB", tmp_path / "engine.sqlite3")
    monkeypatch.setattr(series, "FINANCE_DB", tmp_path / "finance.sqlite3")
    monkeypatch.setenv("FREE_CONFIRM", "1")
    database.initialize()
    registry = ProviderRegistry()
    registry.register(
        "free-llm", "llm", "groq", ["text_generation"],
        license_status="commercial_ok",
        metadata={"cost_tier": "free", "free_tier_confirmation_env": "FREE_CONFIRM"},
    )
    registry.set_capacity("free-llm", remaining=10, health="healthy")

    class RateLimited:
        async def execute(self, capability, payload):
            from app.providers.base import ProviderError
            raise ProviderError("rate limited", retryable=True, consumed=True, cooldown_seconds=45)

    base = ResourceRouter(registry)
    base.attach("free-llm", RateLimited())
    with pytest.raises(ProviderError):
        asyncio.run(series.FreeOnlyRouter(base).execute("text_generation", {"prompt": "test"}))

    state = registry.get("free-llm")
    assert state["health"] == "degraded"
    assert state["cooldown_until"]


def test_animated_production_requires_all_youtube_ad_revenue_milestones():
    from app.animation.comedy_series import monetization_milestone_status, require_animated_production_milestones
    base = {
        "YOUTUBE_MONETIZATION_SUBSCRIBERS": "1000",
        "YOUTUBE_QUALIFIED_WATCH_HOURS_365D": "4000",
        "YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D": "0",
        "YOUTUBE_YPP_AD_REVENUE_APPROVED": "1",
        "YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED": "1",
        "YOUTUBE_MONETIZATION_EVIDENCE": "YouTube Studio Earn approval record",
    }
    assert monetization_milestone_status(base)["enabled"] is True
    assert require_animated_production_milestones(base)["enabled"] is True


def test_animated_production_is_not_gated_by_ypp_approval():
    from app.animation.comedy_series import monetization_milestone_status, require_animated_production_milestones
    env = {
        "YOUTUBE_MONETIZATION_SUBSCRIBERS": "1200",
        "YOUTUBE_QUALIFIED_WATCH_HOURS_365D": "4100",
        "YOUTUBE_YPP_AD_REVENUE_APPROVED": "0",
        "YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED": "0",
        "YOUTUBE_MONETIZATION_EVIDENCE": "",
    }
    status = monetization_milestone_status(env)
    assert status["checks"]["ad_revenue_thresholds_met"] is True
    assert status["enabled"] is True
    assert status["production_gate"] == "disabled"
    assert require_animated_production_milestones(env)["enabled"] is True


def test_animated_production_gate_supports_shorts_or_watch_hour_route():
    from app.animation.comedy_series import monetization_milestone_status
    common = {
        "YOUTUBE_MONETIZATION_SUBSCRIBERS": "1000",
        "YOUTUBE_YPP_AD_REVENUE_APPROVED": "1",
        "YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED": "1",
        "YOUTUBE_MONETIZATION_EVIDENCE": "Earn tab approval",
    }
    shorts = common | {"YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D": "10000000"}
    assert monetization_milestone_status(shorts)["enabled"] is True


def test_malformed_ypp_metrics_are_informational_not_a_production_gate():
    from app.animation.comedy_series import monetization_milestone_status
    env = {
        "YOUTUBE_MONETIZATION_SUBSCRIBERS": "many",
        "YOUTUBE_QUALIFIED_WATCH_HOURS_365D": "NaN",
        "YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D": "-1",
        "YOUTUBE_YPP_AD_REVENUE_APPROVED": "1",
        "YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED": "1",
        "YOUTUBE_MONETIZATION_EVIDENCE": "Earn tab",
    }
    status = monetization_milestone_status(env)
    assert status["enabled"] is True
    assert status["checks"]["ad_revenue_thresholds_met"] is False


def test_every_character_is_configured_for_a_sealed_mask():
    from app.animation.rigged_2d import normalize_scene, render_frame
    scene = {
        "animation": {
            "background": "war_factory",
            "characters": [
                {"name": "Ruin", "action": "attack"},
                {"name": "Radiant Champion", "action": "attack"},
                {"name": "Saint Aurelia", "action": "cast"},
                {"name": "Princess", "action": "run"},
            ],
        }
    }
    normalized = normalize_scene(scene)
    assert normalized["background"] == "war_factory"
    assert all(item["face_covering"] == "sealed_eerie_mask" for item in normalized["characters"])
    frame = render_frame(scene, 0.5, width=320, height=568)
    assert frame.size == (320, 568)



def test_in_progress_episode_is_recovered_without_generating_a_duplicate(tmp_path, monkeypatch):
    import json
    from app.database import database
    from app.database.database import initialize
    from app.animation.episode_store import recover_completed_episode
    from app.queue.queue import JobQueue

    db_path = tmp_path / "in-progress.sqlite3"
    monkeypatch.setattr(database, "DEFAULT_DB", db_path)
    monkeypatch.setenv("ANIMATION_STORY_BIBLE", str(tmp_path / "story.json"))
    initialize(db_path)
    episode = {"title": "The Warden's Debt", "continuity_update": {"open_threads": ["The sealed gate"]}}
    q = JobQueue()
    render_id = q.enqueue(
        "render_animation", {"content_id": "animated-comedy-00003"},
        compute_class="heavy",
    )
    with database.connect() as db:
        db.execute(
            """INSERT INTO content_items(id,type,title,status,priority,spoiler_level,metadata_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            ("animated-comedy-00003", "animated_comedy_short", episode["title"], "rendering",
             75, 0, json.dumps({
                 "episode": episode, "episode_number": 3,
                 "production": {"state": "rendering", "render_job_id": render_id},
             }), "2026-01-01", "2026-01-01"),
        )
        db.execute(
            "INSERT INTO production_manifests(content_id,manifest_json,updated_at) VALUES(?,?,?)",
            ("animated-comedy-00003", json.dumps({"state": "rendering"}), "2026-01-01"),
        )
    story = json.loads(json.dumps(DEFAULT_STORY))
    story["continuity"]["episode_number"] = 2
    result = recover_completed_episode("animated-comedy-00003", story, 3)
    assert result["status"] == "rendering"
    assert result["render_job_id"] == render_id
    assert result["recovered_existing"] is True
    assert not (tmp_path / "story.json").exists()
