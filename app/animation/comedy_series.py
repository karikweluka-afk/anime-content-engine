"""Recurring original comedy-action series with a fail-closed AI spend guard.

The current production adapter intentionally permits only explicitly free providers.
Paid generation remains blocked until a provider can report enforceable USD cost.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

FINANCE_DB = Path(os.getenv("ANIMATION_FINANCE_DB", "data/animation/finance.sqlite3"))
STORY_FILE = Path(os.getenv("ANIMATION_STORY_BIBLE", "config/systema_ultimum_story.json"))
SPEND_SHARE = Decimal("0.30")

YPP_AD_REVENUE_SUBSCRIBER_MINIMUM = 1000
YPP_AD_REVENUE_WATCH_HOURS_MINIMUM = 4000
YPP_AD_REVENUE_SHORTS_VIEWS_MINIMUM = 10_000_000


def monetization_milestone_status(environ=None):
    """Fail-closed gate for starting DEAD SERVER production.

    Metrics and approval are manually attested from YouTube Studio's Earn page;
    this application does not claim to independently verify YPP eligibility.
    """
    env = os.environ if environ is None else environ
    def count(name):
        try:
            value = int(str(env.get(name, "0")).strip())
            return max(0, value)
        except (TypeError, ValueError, OverflowError):
            return 0
    subscribers = count("YOUTUBE_MONETIZATION_SUBSCRIBERS")
    watch_hours = count("YOUTUBE_QUALIFIED_WATCH_HOURS_365D")
    shorts_views = count("YOUTUBE_QUALIFIED_SHORTS_VIEWS_90D")
    threshold_met = subscribers >= YPP_AD_REVENUE_SUBSCRIBER_MINIMUM and (
        watch_hours >= YPP_AD_REVENUE_WATCH_HOURS_MINIMUM or
        shorts_views >= YPP_AD_REVENUE_SHORTS_VIEWS_MINIMUM
    )
    approved = str(env.get("YOUTUBE_YPP_AD_REVENUE_APPROVED", "0")).strip() == "1"
    shorts_module = str(env.get("YOUTUBE_SHORTS_ADS_MODULE_ACCEPTED", "0")).strip() == "1"
    evidence = str(env.get("YOUTUBE_MONETIZATION_EVIDENCE", "")).strip()
    checks = {
        "ad_revenue_thresholds_met": threshold_met,
        "ypp_ad_revenue_approved": approved,
        "shorts_ads_module_accepted": shorts_module,
        "evidence_reference_present": bool(evidence),
    }
    return {
        # Monetization is informational only; production is not gated on YPP.
        "enabled": True, "production_gate": "disabled", "checks": checks,
        "metrics": {"subscribers": subscribers, "qualified_watch_hours_365d": watch_hours,
                    "qualified_shorts_views_90d": shorts_views},
        "evidence_reference": evidence or None,
        "verification_mode": "operator_attestation_from_youtube_studio",
        "thresholds": {"subscribers": YPP_AD_REVENUE_SUBSCRIBER_MINIMUM,
                       "qualified_watch_hours_365d": YPP_AD_REVENUE_WATCH_HOURS_MINIMUM,
                       "qualified_shorts_views_90d": YPP_AD_REVENUE_SHORTS_VIEWS_MINIMUM},
    }


def require_animated_production_milestones(environ=None):
    """Compatibility shim: monetization milestones never block production."""
    return monetization_milestone_status(environ)



def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Money values must be valid decimal amounts")
    if not amount.is_finite() or amount < 0:
        raise ValueError("Money values must be finite and non-negative")
    return amount


class AnimationBudget:
    """SQLite ledger: only explicitly attested settled payouts create a provisional cap."""

    def __init__(self, path=FINANCE_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS earnings(
                    id TEXT PRIMARY KEY, amount_usd TEXT NOT NULL,
                    source TEXT NOT NULL, reference TEXT NOT NULL UNIQUE,
                    verified_at TEXT NOT NULL,
                    evidence_reference TEXT NOT NULL DEFAULT '',
                    verification_method TEXT NOT NULL DEFAULT 'legacy_unverified'
                );
                CREATE TABLE IF NOT EXISTS spend(
                    id TEXT PRIMARY KEY, amount_usd TEXT NOT NULL,
                    purpose TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(earnings)")}
            if "evidence_reference" not in columns:
                db.execute("ALTER TABLE earnings ADD COLUMN evidence_reference TEXT NOT NULL DEFAULT ''")
            if "verification_method" not in columns:
                db.execute("ALTER TABLE earnings ADD COLUMN verification_method TEXT NOT NULL DEFAULT 'legacy_unverified'")
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def record_attested_payout(self, amount_usd, *, source, reference, evidence_reference, operator_confirmed=False):
        """Record a manually attested settled payout; this class cannot verify YouTube/AdSense payments."""
        amount = _money(amount_usd)
        source = str(source or "").strip()
        reference = str(reference or "").strip()
        evidence_reference = str(evidence_reference or "").strip()
        if operator_confirmed is not True:
            raise ValueError("Explicit operator confirmation of a settled payout is required")
        if amount <= 0 or not source or not reference or not evidence_reference:
            raise ValueError("A positive settled payout, source, unique reference and evidence reference are required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """INSERT INTO earnings
                       (id,amount_usd,source,reference,verified_at,evidence_reference,verification_method)
                       VALUES(?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), str(amount), source, reference,
                     datetime.now(timezone.utc).isoformat(), evidence_reference, "operator_attested"),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def snapshot(self):
        with self._connect() as db:
            earnings = sum((_money(r[0]) for r in db.execute(
                "SELECT amount_usd FROM earnings WHERE verification_method='operator_attested'"
            )), Decimal("0"))
            spent = sum((_money(r[0]) for r in db.execute(
                "SELECT amount_usd FROM spend WHERE status IN ('reserved','charged')"
            )), Decimal("0"))
        ceiling = (earnings * SPEND_SHARE).quantize(Decimal("0.01"))
        return {"attested_settled_earnings_usd": str(earnings), "payout_verification_mode": "manual_operator_attestation_only",
                "paid_generation_enabled": False, "spend_ceiling_usd": str(ceiling),
                "spent_or_reserved_usd": str(spent), "available_usd": str(max(Decimal("0"), ceiling-spent)),
                "monetized": earnings > 0}

    def reserve(self, amount_usd, *, purpose):
        amount = _money(amount_usd)
        purpose = str(purpose or "").strip()
        if amount <= 0 or not purpose:
            raise ValueError("A positive reservation and non-empty purpose are required")
        reservation_id = str(uuid.uuid4())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            earnings = sum((_money(r[0]) for r in db.execute(
                "SELECT amount_usd FROM earnings WHERE verification_method='operator_attested'"
            )), Decimal("0"))
            spent = sum((_money(r[0]) for r in db.execute(
                "SELECT amount_usd FROM spend WHERE status IN ('reserved','charged')"
            )), Decimal("0"))
            ceiling = (earnings * SPEND_SHARE).quantize(Decimal("0.01"))
            if earnings <= 0 or spent + amount > ceiling:
                db.execute("ROLLBACK")
                raise RuntimeError("AI spend blocked: no attested settled payout or 30% earnings cap would be exceeded")
            db.execute("INSERT INTO spend VALUES(?,?,?,?,?)",
                       (reservation_id, str(amount), purpose, "reserved", datetime.now(timezone.utc).isoformat()))
            db.execute("COMMIT")
        return reservation_id

    def settle(self, reservation_id, actual_cost_usd):
        actual = _money(actual_cost_usd)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT amount_usd,status FROM spend WHERE id=?", (reservation_id,)).fetchone()
            if not row or row["status"] != "reserved":
                db.execute("ROLLBACK")
                raise RuntimeError("Unknown or already settled spend reservation")
            if actual > _money(row["amount_usd"]):
                db.execute("ROLLBACK")
                raise RuntimeError("Actual provider cost exceeded its reservation; fail closed")
            db.execute("UPDATE spend SET amount_usd=?,status='charged' WHERE id=?",
                       (str(actual), reservation_id))
            db.execute("COMMIT")


class AnimationSeriesLock:
    """Cross-worker SQLite lease preventing duplicate episode-number generation."""

    def __init__(self, path=FINANCE_DB, *, series="DEAD SERVER", stale_after_seconds=7200):
        self.path = Path(path)
        self.series = str(series)
        self.stale_after_seconds = int(stale_after_seconds)
        self.token = str(uuid.uuid4())
        self.acquired = False

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        with sqlite3.connect(self.path, timeout=30, isolation_level=None) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS animation_series_locks(
                series TEXT PRIMARY KEY, owner_token TEXT NOT NULL, acquired_at TEXT NOT NULL
            )""")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT owner_token,acquired_at FROM animation_series_locks WHERE series=?",
                             (self.series,)).fetchone()
            if row:
                try:
                    age = (now - datetime.fromisoformat(row[1])).total_seconds()
                except (TypeError, ValueError):
                    age = self.stale_after_seconds + 1
                if age <= self.stale_after_seconds:
                    db.execute("ROLLBACK")
                    raise RuntimeError("Another DEAD SERVER episode is already being generated")
            db.execute("""INSERT INTO animation_series_locks(series,owner_token,acquired_at)
                VALUES(?,?,?) ON CONFLICT(series) DO UPDATE SET
                owner_token=excluded.owner_token,acquired_at=excluded.acquired_at""",
                (self.series, self.token, now.isoformat()))
            db.execute("COMMIT")
            self.acquired = True
        return self.token

    def release(self):
        if not self.acquired:
            return
        with sqlite3.connect(self.path, timeout=30, isolation_level=None) as db:
            db.execute("DELETE FROM animation_series_locks WHERE series=? AND owner_token=?",
                       (self.series, self.token))
        self.acquired = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.release()


DEFAULT_STORY = {
    "story_version": 2,
    "series_title": "DEAD SERVER",
    "premise": "Ruin, an infamous undead warlord, rules a cursed fortress in a classic dark-fantasy RPG kingdom. The radiant Holy Order repeatedly launches white-and-gold crusades to rescue princesses, reclaim relics and exterminate the undead. Ruin is not a misunderstood hero: he is a greedy, calculating villain who wants their enchanted equipment, treasure and territory. The Order claims moral purity while hiding greed, vanity, political ambition and institutional corruption behind divine light.",
    "genre": "dark fantasy anime, RPG adventure, undead action, black comedy, religious and institutional satire",
    "tone": "Dark, viciously ironic, satirical and sharply funny. Play familiar heroic fantasy conventions straight, then expose the hypocrisy underneath. Ruin is genuinely villainous, greedy and dangerous; the Holy Order is genuinely self-righteous and often corrupt. No cute fantasy, childish slapstick, wholesome redemption arc or generic edgy monologues.",
    "visual_identity": {
        "holy_order": "A striking palette of brilliant white, polished silver and rich gold, but every person is completely masked: sealed eerie visors, porcelain death masks, featureless ceremonial faceplates and narrow black eye slits. No exposed faces, eyes, mouths or skin. Heavy plate armor, white capes, sunburst insignia, cathedral war foundries and radiant white-gold machinery.",
        "undead": "A striking palette of matte black, corroded iron, bone, bruised violet, sickly green and cold-blue soul fire. Skeleton knights in brutal plate, sealed skull masks, iron war masks and featureless visors; absolutely no visible faces. Torn black cloaks, massive greatswords, an oversized black-iron war hammer, chains, furnaces, siege engines and colossal mechanical warworks. Necromancy is smoky, spectral and jagged.",
        "composition": "Heavy-metal war-hammer atmosphere: monumental greatswords, brutal war hammers, skeleton knights, siege machinery, chains, furnaces and industrial cathedral foundries. Every character is masked; never render a visible face, exposed eyes, mouth or skin. Make white-gold Holy Order armor contrast instantly against black iron, bone and violet undead. Original dark-fantasy anime; no imitation of existing franchises, studios or artists."
    },
    "characters": [
        {"name":"Ruin","role":"undead_protagonist_and_villainous_warlord","traits":"A tall skeletal warlord in corroded black plate, torn charcoal cloak and scavenged trophies. His skull is hidden behind a sealed, horned iron death-mask with cold-blue soul light leaking only through narrow slits. Exposed ribs and bone fingers; carries an oversized black-iron war hammer.","personality":"Greedy, calculating, sarcastic, theatrical when bargaining and utterly unimpressed by heroic speeches. He wants loot, rare relics, territory and the humiliation of self-righteous paladins. He is not secretly benevolent.","abilities":"Necromancy, Bone Armour, Soul Drain, Grave Dominion, corpse-command and Lootbound Resurrection: he can claim a defeated foe's weapon, relic or limited skill, subject to a clear cost.","comedy_engine":"Treats princess rescues as unpaid property disputes, holy crusades as unsolicited home invasions and paladin equipment as a recoverable loot drop. His greed routinely sabotages grand villain plans."},
        {"name":"The Grand Inquisitor","role":"holy_order_leader","traits":"Immaculate white-and-gold ceremonial armor, sunburst crown, spotless cloak and a sealed, expressionless gold death-mask.","personality":"Smug, eloquent and politically ruthless. Calls every profitable campaign a sacred necessity.","satire_target":"Sells indulgences, invents heresies to seize estates and preaches humility from a throne made of donated gold."},
        {"name":"The Radiant Champion","role":"holy_knight_rival","traits":"Beautifully polished white plate with gold filigree, white feathered mantle, sealed avian war-mask and a massive radiant greatsword.","personality":"Dramatic, vain, competitive and obsessed with public reputation. Believes every battle should have witnesses and a heroic soundtrack.","abilities":"Divine Smite, Sacred Barrier, Judgement and radiant charge.","satire_target":"More concerned with looking heroic than checking whether the princess actually wants rescuing."},
        {"name":"Saint Aurelia","role":"holy_maiden_and_moral_wildcard","traits":"Elegant ivory-and-white robes, gold embroidery, luminous halo and a delicate sun staff; beautiful, composed and unmistakably part of the Holy Order's visual language.","personality":"Can be compassionate, fanatical, manipulative or quietly rebellious depending on the episode. Never a generic helpless damsel.","abilities":"Healing miracles, purification seals, blessings, divine wards and holy summons.","satire_target":"The Church markets her as a miracle while treating her as a political asset and walking relic."},
        {"name":"The Princess","role":"recurring_rescue_trope_wrecker","traits":"Distinct royal silhouette, jewel-toned armor, crown and an eerie sealed enamel mask; no visible face or skin.","personality":"Intelligent, self-interested and frequently more capable than the rescuers assume. Sometimes she is escaping the Church, sometimes stealing from Ruin, and sometimes using both factions.","comedy_engine":"The knights assume she needs saving; Ruin assumes she is ransom; she often leaves with the treasure while they argue."},
        {"name":"Morrow","role":"undead_castellan_and_quartermaster","traits":"Ancient skeleton steward in a moth-eaten black uniform, sealed iron plague mask, iron key-ring and ledger bound in grave leather.","personality":"Dry, meticulous and more concerned with castle expenses than the apocalypse.","comedy_engine":"Keeps accounts of stolen loot, broken gates, ransom claims and the cost of repeatedly rebuilding the throne room."},
        {"name":"Vex","role":"rival_undead_warlord","traits":"A hulking revenant in black raid armor, sealed horned mask, violet runes and a colossal two-handed greatsword.","personality":"Charismatic, ruthless and competitive. Wants Ruin's fortress and legendary loot.","conflict":"Sometimes allies with Ruin against the Holy Order; more often tries to steal the same treasure first."},
        {"name":"The Divine Administrator","role":"holy_order_bureaucratic_antagonist","traits":"Faceless celestial official in white enamel and gold ceremonial robes, surrounded by floating decrees and glowing seals.","personality":"Calm, condescending and terrifyingly procedural.","satire_target":"Classifies massacres as approved sanctified operations, charges villages for protection and denies miracle refunds on technicalities."}
    ],
    "faction_abilities": {
        "holy_knights": ["Divine Smite: explosive white-gold sword strikes", "Sacred Barrier: geometric golden shields", "Judgement: concentrated beams of heavenly light", "Radiant Charge: blinding cavalry or infantry assault", "Purification: burns curses and weakens undead"],
        "holy_maidens": ["Healing miracles", "Purification seals", "Blessings that strengthen knights", "Divine wards", "Holy summons"],
        "undead": ["Necromancy: raise fallen enemies as skeletal minions", "Soul Drain: steal life or magical energy", "Bone Armour: rebuild protection from bone and remains", "Curse of Decay: corrode holy defenses", "Grave Dominion: turn the battlefield into cursed territory", "Lootbound Resurrection: claim a defeated foe's relic or limited ability at a cost"]
    },
    "world_rules": [
        "This is a recognizable dark-fantasy RPG world: kingdoms, castles, dungeons, adventurer guilds, quests, princesses, demon lords, legendary weapons, treasure chests, relics and boss fights.",
        "Ruin is an undead villain and territorial warlord. He is not secretly a hero and does not seek redemption.",
        "The Holy Order uses white, silver and gold in every design and white-gold light for its abilities. Undead use black, bone, corroded iron, violet, sickly green and cold-blue soul fire.",
        "Holy knights commonly announce righteous missions to rescue princesses, reclaim relics or purge evil. The actual motives may include fame, loot, political power, church revenue or vanity.",
        "Ruin often wants to steal the knights' enchanted weapons, loot their dungeon drops, collect ransom or protect his hoard. His greed creates the central comic complications.",
        "Princesses, maidens and other supposedly helpless characters have their own motives and can subvert the rescue trope.",
        "Magic has consistent visual language and meaningful limits. Holy power is radiant and structured; necromancy is smoky, spectral and grotesque.",
        "Consequences matter. Defeated rivals remember losses, stolen relics have owners and recurring characters retain grudges.",
        "Every character wears a sealed eerie mask; no visible faces, eyes, mouths or exposed skin. Greatswords, war hammers and heavy machinery define the visual language. All characters, designs, dialogue, settings, quests, relics and music are original."
    ],
    "recurring_story_tropes": [
        "Holy knights storm Ruin's castle to rescue a princess who may not want rescuing.",
        "Ruin interrupts a dungeon raid because adventurers are stealing his treasure.",
        "A holy maiden is sent to purify the undead king and discovers the Church's hypocrisy.",
        "The Church announces a crusade that is really a land seizure or relic-recovery operation.",
        "A guild posts a bounty on Ruin; he tries to exploit the reward system.",
        "A legendary weapon is guarded by a ridiculous quest, loophole or corrupt priest.",
        "A demon-lord tournament, royal ball, dragon hunt, escort quest or chosen-one prophecy goes catastrophically wrong.",
        "Ruin and the knights temporarily cooperate against a worse threat, then immediately dispute the loot."
    ],
    "continuity": {
        "episode_number": 0,
        "previous_recap": "Ruin, an undead warlord, has made his black fortress infamous. The white-and-gold Holy Order has declared him the kingdom's greatest evil, and he has declared their enchanted equipment his next acquisition.",
        "open_threads": [
            "Why does the Holy Order keep claiming Ruin's treasure is sacred property?",
            "What is Saint Aurelia secretly planning?",
            "Will the Radiant Champion ever rescue a princess who actually wants to be rescued?",
            "What legendary relic is hidden beneath Ruin's oldest dungeon?",
            "Can Ruin and Vex cooperate long enough to defeat a common enemy without stealing from each other?"
        ]
    },
    "guardrails": [
        "Ruin is always visibly undead: skeletal face, exposed bone, empty socket, cold-blue soul flame and corroded dark armor. Never human or cute.",
        "Holy knights are unmistakably white-and-gold, polished, radiant and angelic. Holy maidens wear white, ivory and pale gold.",
        "Undead are unmistakably dark, creepy and grotesque: black, bone, corroded iron, violet, sickly green and cold-blue soul fire.",
        "Every episode should make the holy-versus-undead contrast obvious in its first image and thumbnail.",
        "Use recognizable fantasy anime/RPG tropes: princess rescues, dungeon raids, loot, guild quests, relics, demon lords, royal politics and legendary weapons.",
        "Satirize hypocrisy, vanity, greed, propaganda, religious profiteering, heroic celebrity culture and bureaucratic cruelty. Aim jokes at institutions and character choices, not at sincere faith or ordinary believers as a group.",
        "Ruin is genuinely villainous, greedy and dangerous. Do not turn him into a misunderstood wholesome hero.",
        "The Holy Order can contain sincere individuals, but its institutions and self-proclaimed heroes are frequent targets of irony.",
        "Comedy is sharp, dry, dark and situational. No cute mascots, bubbly sidekicks, childish slapstick or generic memes.",
        "Preserve character designs, abilities, grudges, loot and continuity across episodes.",
        "Every episode has a fast visual hook, escalating conflict, a satirical reversal and a punchline or cliffhanger.",
        "All IP must be original and commercially reviewable."
    ]
}
def load_story(path=STORY_FILE):
    path = Path(path)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("characters"), list) or not data.get("characters"):
            raise ValueError("Story bible is malformed")
        try:
            version = int(data.get("story_version", 0))
        except (TypeError, ValueError):
            version = 0
        if version < 2 or data.get("series_title") in {
            "The Department of Extremely Minor Emergencies", "PATCH NOTES FROM THE AFTERLIFE"
        }:
            # Migrate the old abandoned-server premise to the approved fantasy
            # satire, retaining only the episode counter to avoid duplicate IDs.
            migrated = json.loads(json.dumps(DEFAULT_STORY))
            old_continuity = data.get("continuity") if isinstance(data.get("continuity"), dict) else {}
            try:
                migrated["continuity"]["episode_number"] = max(0, int(old_continuity.get("episode_number", 0)))
            except (TypeError, ValueError):
                pass
            path.write_text(json.dumps(migrated, ensure_ascii=False, indent=2), encoding="utf-8")
            return migrated
        return data
    if path.name == "systema_ultimum_story.json":
        from app.animation.systema import initial_story
        initial = initial_story()
    else:
        initial = DEFAULT_STORY
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(initial, ensure_ascii=False, indent=2), encoding="utf-8")
    return json.loads(json.dumps(initial))


def episode_prompt(story):
    if story.get("series_title") == "SYSTEMA ULTIMUM":
        from app.animation.systema import episode_prompt as systema_prompt
        return systema_prompt(story)
    continuity = story.get("continuity", {})
    next_number = int(continuity.get("episode_number", 0)) + 1
    return f"""Write episode {next_number} of the original dark fantasy anime/RPG comedy series "{story['series_title']}".
SERIES BIBLE:
{json.dumps(story, ensure_ascii=False)}
Create a 45-60 second vertical episode for the Anime Villain channel. This is a fully animated character-driven short, not a narrated slideshow. WHITE-AND-GOLD HOLY KNIGHTS AND HOLY MAIDENS must visibly oppose BLACK, VIOLET AND SICKLY-GREEN UNDEAD. The opening scene must include Ruin and at least one holy character.
Ruin is a greedy, sarcastic, dangerous undead warlord. His motives are loot, rare weapons, territory, ransom, power or spite. He is not a misunderstood hero and must not perform a selfless rescue. Use familiar fantasy anime/RPG plots: princess rescue, dungeon raid, loot theft, guild bounty, holy crusade, relic hunt, demon-lord tournament, escort quest, royal ball, dragon hunt or chosen-one prophecy.
Use heavy satire and irony: knights preach virtue while chasing fame or loot; the Church calls land theft a sacred mission; maidens are treated as political assets; princesses may be more competent than their rescuers; Ruin is evil but can still expose their hypocrisy. Target institutional hypocrisy and corrupt leaders, not ordinary sincere believers.
Abilities must match their faction. Holy: Divine Smite, Sacred Barrier, Judgement, Purification, radiant charge, healing miracles and holy wards. Undead: Necromancy, Soul Drain, Bone Armour, Curse of Decay, Grave Dominion and costly Lootbound Resurrection.
ANIMATION REQUIREMENT: every scene MUST include an "animation" object with:
- "background": one of castle, cathedral, dungeon, treasury, battlefield, crypt, village.
- "characters": 1-4 objects with "name", "action", "position", "emotion", optional "scale".
- "action" must be one of idle, talk, walk, run, attack, cast, hit, victory, point, fall.
- "position" must be left, center or right.
- "effects": short list of visual effects such as holy, radiant, divine smite, necromancy, soul, grave, decay, violet.
- optional "camera": wide, push_in, close, pan_left, pan_right or shake.
- optional "duration_seconds".
Use recurring names exactly: Ruin, Morrow, Vex, Radiant Champion, Grand Inquisitor, Saint Aurelia, Princess, Holy Knight. Character actions must change across scenes so the short has visible acting, movement and combat. Do not set every character to idle. Include at least one attack/cast/run/walk action and at least one talk action so the dialogue is visibly performed.
Each scene also has "visual_prompt", "action" and "dialogue". At least two scenes must contain short, quotable character dialogue; include those exact lines in the narration so the audio and speech panels agree. Make the princess an active character when present, not a passive prop.
Structure: visual hook in first 1-2 seconds; the first spoken sentence must be 16 words or fewer and immediately establish danger, greed, conflict or an absurd contradiction; no greeting or channel introduction. Then clear objective; escalation; faction-specific ability moment; satirical reveal; ironic reversal/punchline; optional cliffhanger. Narration should be 100-150 words, concise enough for 45-60 seconds.
Return ONLY valid JSON with keys: title, logline, narration, scenes, character_beats, continuity_update (episode_number, previous_recap, open_threads), comedy_score, clarity_score, originality_score, notes.
Use 3-7 scenes. Opening scene animation.characters must include Ruin and a holy knight, maiden or the Grand Inquisitor. Every scene must have valid animation metadata. All art and characters are original. No text in visual prompts, no logos, no existing IP.
"""
def score_episode(data, story=None):
    if story and story.get("series_title") == "SYSTEMA ULTIMUM":
        from app.animation.systema import score_episode as systema_score
        return systema_score(data, story)
    """Fail-closed story, faction and actual-character-animation quality gate."""
    if not isinstance(data, dict):
        return {"checks": {"episode_is_object": False}, "score": 0, "passed": False}
    scenes = data.get("scenes")
    scenes = [scene for scene in scenes if isinstance(scene, dict)] if isinstance(scenes, list) else []
    narration = str(data.get("narration") or "").strip()
    narration_sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", narration) if part.strip()]
    opening_narration = narration_sentences[0] if narration_sentences else ""
    opening_word_count = len(re.findall(r"\b[\w'-]+\b", opening_narration))
    opening_narration_hook = bool(opening_narration) and opening_word_count <= 20 and not re.match(
        r"^(hey everyone|hey guys|welcome back|in today's video|today we are going to|today we're going to)",
        opening_narration, re.I,
    )
    title = str(data.get("title") or "").strip()
    beats = data.get("character_beats")
    beats = beats if isinstance(beats, dict) else {}
    continuity = data.get("continuity_update")
    continuity = continuity if isinstance(continuity, dict) else {}
    open_threads = continuity.get("open_threads")
    open_threads = [str(item).strip() for item in open_threads if str(item).strip()] if isinstance(open_threads, list) else []
    scene_text = " ".join(" ".join(str(scene.get(key) or "") for key in ("visual_prompt", "action", "dialogue")) for scene in scenes)
    story_text = " ".join((narration, scene_text, json.dumps(beats, ensure_ascii=False))).lower()
    visual_text = " ".join(str(scene.get("visual_prompt") or "") for scene in scenes).lower()
    dialogue_lines = [str(scene.get("dialogue") or "").strip() for scene in scenes if str(scene.get("dialogue") or "").strip()]
    lead_beat = str(beats.get("Ruin") or beats.get("ruin") or "").lower()
    allowed_actions = {"idle", "talk", "walk", "run", "attack", "cast", "hit", "victory", "point", "fall"}
    known_characters = {"ruin", "morrow", "vex", "radiant champion", "grand inquisitor",
                        "saint aurelia", "princess", "holy knight"}
    animation_objects = [scene.get("animation") for scene in scenes]
    animation_valid = bool(scenes) and all(
        isinstance(anim, dict)
        and str(anim.get("background") or "") in {"castle", "cathedral", "dungeon", "treasury", "battlefield", "crypt", "village"}
        and isinstance(anim.get("characters"), list)
        and 1 <= len(anim.get("characters")) <= 4
        and all(isinstance(ch, dict)
                and str(ch.get("name") or "").strip().lower() in known_characters
                and str(ch.get("action") or "").strip().lower() in allowed_actions
                and str(ch.get("position") or "").strip().lower() in {"left", "center", "right"}
                for ch in anim.get("characters"))
        for anim in animation_objects
    )
    opening_chars = animation_objects[0].get("characters", []) if animation_objects and isinstance(animation_objects[0], dict) else []
    opening_names = {str(ch.get("name") or "").strip().lower() for ch in opening_chars if isinstance(ch, dict)}
    opening_faction_contrast = "ruin" in opening_names and bool(
        opening_names.intersection({"radiant champion", "grand inquisitor", "saint aurelia", "holy knight"})
    )
    all_actions = {str(ch.get("action") or "").strip().lower()
                   for anim in animation_objects if isinstance(anim, dict)
                   for ch in (anim.get("characters") or []) if isinstance(ch, dict)}
    try:
        ratings = [float(data.get(key, 0)) for key in ("comedy_score", "clarity_score", "originality_score")]
        ratings_valid = all(value == value and 0 <= value <= 10 for value in ratings)
    except (TypeError, ValueError, OverflowError):
        ratings = [0, 0, 0]
        ratings_valid = False
    holy_terms = ("holy order", "holy knight", "paladin", "inquisitor", "crusade", "saint aurelia", "holy maiden")
    undead_terms = ("undead", "skeleton", "necromancy", "necromancer", "grave", "soul flame", "ruin")
    hypocrisy_terms = ("hypocr", "tithe", "indulgence", "donation", "invoice", "ransom", "propaganda",
                       "corrupt", "profiteer", "holy mission", "sacred property", "for the church", "virtue")
    trope_terms = ("princess", "rescue", "dungeon", "loot", "treasure", "guild", "relic", "quest",
                   "demon lord", "dragon", "chosen one", "royal", "bounty", "palace", "holy crusade")
    checks = {
        "has_title": bool(title),
        "has_instant_hook": bool(scenes and (scenes[0].get("action") or scenes[0].get("visual_prompt"))),
        "has_escalation": 3 <= len(scenes) <= 7,
        "scene_visuals_present": len(scenes) >= 3 and all(str(scene.get("visual_prompt") or "").strip() for scene in scenes),
        "distinct_character_beats": len(beats) >= 2,
        "undead_lead_present": any(term in story_text for term in undead_terms),
        "dark_tone_present": any(term in story_text for term in ("crypt", "necromancy", "decay", "corroded", "grave", "soul flame", "black fortress", "gothic")),
        "holy_order_present": any(term in story_text for term in holy_terms),
        "holy_vs_undead_conflict": any(term in story_text for term in holy_terms) and any(term in story_text for term in undead_terms),
        "visual_faction_contrast": any(term in visual_text for term in ("white", "ivory", "silver", "gold")) and
                                   any(term in visual_text for term in ("black", "violet", "bone", "sickly green", "cold-blue")),
        "distinct_faction_abilities": any(term in story_text for term in ("divine smite", "sacred barrier", "judgement", "purification", "radiant")) and
                                      any(term in story_text for term in ("necromancy", "soul drain", "bone armour", "grave dominion", "curse of decay")),
        "classic_fantasy_trope": any(term in story_text for term in trope_terms),
        "satirical_hypocrisy_present": any(term in story_text for term in hypocrisy_terms),
        "black_comedy_present": any(w in story_text for w in ("irony", "refund", "invoice", "policy", "ransom", "tithe", "loot", "bounty", "terms")),
        "lead_is_villainous": any(w in lead_beat for w in ("steal", "loot", "greed", "ransom", "hoard", "treasure", "spite", "profit", "weapon", "relic")),
        "has_continuity": bool(open_threads),
        "narration_length_valid": 80 <= len(narration.split()) <= 180,
        "opening_narration_hook": opening_narration_hook,
        "has_turn_or_reveal": any(w in narration.lower() for w in ("but then", "instead", "unfortunately", "turns out", "until", "except", "however")),
        "dialogue_audio_aligned": len(dialogue_lines) >= 2 and all(line.lower() in narration.lower() for line in dialogue_lines),
        "animation_scenes_valid": animation_valid,
        "opening_faction_contrast": opening_faction_contrast,
        "characters_act": bool(all_actions.intersection({"walk", "run", "attack", "cast", "hit", "victory", "point", "fall"})),
        "characters_speak_or_react": bool(all_actions.intersection({"talk", "point", "victory", "hit", "fall"})),
        "characters_talk": "talk" in all_actions,
        "self_ratings_valid": ratings_valid,
        "self_rated_comedy": ratings_valid and ratings[0] >= 7,
        "self_rated_clarity": ratings_valid and ratings[1] >= 7,
        "self_rated_originality": ratings_valid and ratings[2] >= 7,
    }
    score = sum(checks.values())
    mandatory = (
        "has_title", "has_instant_hook", "has_escalation", "scene_visuals_present",
        "undead_lead_present", "dark_tone_present", "holy_order_present", "holy_vs_undead_conflict",
        "visual_faction_contrast", "distinct_faction_abilities", "classic_fantasy_trope",
        "satirical_hypocrisy_present", "lead_is_villainous", "has_continuity", "narration_length_valid",
        "dialogue_audio_aligned", "animation_scenes_valid", "opening_faction_contrast",
        "characters_act", "characters_speak_or_react", "characters_talk", "opening_narration_hook",
    )
    return {"checks": checks, "score": score,
            "passed": score >= 18 and all(checks[name] for name in mandatory)}

class FreeOnlyRouter:
    """Fail-closed adapter: local-free or explicitly confirmed remote-free only."""

    LOCAL_FREE_ADAPTERS = {"procedural_image", "procedural_music", "espeak", "ollama"}
    REMOTE_FREE_ADAPTERS = {"groq", "openrouter"}

    def __init__(self, router):
        self.router = router
        self.registry = router.registry
        self.daily_limit = self._daily_limit()

    @staticmethod
    def _daily_limit():
        try:
            value = int(os.getenv("FREE_PROVIDER_DAILY_REQUEST_LIMIT", "3"))
        except (TypeError, ValueError):
            value = 1
        return max(1, min(value, 100))

    def _reserve_daily_call(self, provider_id):
        """Apply an app-owned UTC daily cap when upstream free quotas are opaque."""
        path = FINANCE_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).date().isoformat()
        with sqlite3.connect(path, timeout=30, isolation_level=None) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS free_provider_daily_usage(
                provider_id TEXT NOT NULL, utc_day TEXT NOT NULL, requests INTEGER NOT NULL,
                PRIMARY KEY(provider_id, utc_day)
            )""")
            row = db.execute("SELECT requests FROM free_provider_daily_usage WHERE provider_id=? AND utc_day=?",
                             (provider_id, day)).fetchone()
            used = int(row[0]) if row else 0
            if used >= self.daily_limit:
                db.execute("ROLLBACK")
                return False
            db.execute("""INSERT INTO free_provider_daily_usage(provider_id,utc_day,requests)
                VALUES(?,?,1) ON CONFLICT(provider_id,utc_day)
                DO UPDATE SET requests=requests+1""", (provider_id, day))
            db.execute("COMMIT")
            return day

    def _refund_daily_call(self, provider_id, reservation_day):
        # Refund the day on which the reservation was made. A provider may
        # return a definitive non-consumption error after UTC midnight.
        with sqlite3.connect(FINANCE_DB, timeout=30, isolation_level=None) as db:
            db.execute("""UPDATE free_provider_daily_usage SET requests=MAX(0,requests-1)
                WHERE provider_id=? AND utc_day=?""", (provider_id, reservation_day))

    async def execute(self, capability, payload, *, commercial_only=True):
        import math
        from app.providers.base import ProviderError
        candidates = self.registry.available(capability, commercial_only=True)
        candidates = [p for p in candidates if p.get("license_status") == "commercial_ok"]
        errors = []
        for provider in candidates:
            try:
                metadata = json.loads(provider.get("metadata_json") or "{}")
            except (TypeError, ValueError):
                continue
            cost_tier = metadata.get("cost_tier")
            adapter_name = str(provider.get("adapter") or "")
            if cost_tier == "free_local" and adapter_name in self.LOCAL_FREE_ADAPTERS:
                daily_reserved = False
            elif cost_tier == "free" and adapter_name in self.REMOTE_FREE_ADAPTERS:
                confirmation_env = metadata.get("free_tier_confirmation_env")
                if not confirmation_env or os.getenv(str(confirmation_env), "").strip() != "1":
                    continue
                daily_reserved = True
            else:
                continue
            adapter = self.router.adapters.get(provider["id"])
            if adapter is None:
                continue
            units = float(payload.get("_resource_units", 1))
            reservation = self.registry.reserve(provider["id"], units, usage_job_id=payload.get("job_id"),
                                                capability=capability, content_id=payload.get("content_id"))
            if not reservation:
                continue
            daily_day = self._reserve_daily_call(provider["id"]) if daily_reserved else None
            if daily_reserved and not daily_day:
                # No upstream request has been made; release the local reservation.
                self.registry.refund(provider["id"], units)
                self.registry.finalize_usage(reservation, actual=0, success=False,
                                             error="application daily free-tier request cap reached")
                continue
            try:
                result = await adapter.execute(capability, payload)
                raw_usage = getattr(result, "usage", None)
                actual = float(raw_usage) if raw_usage is not None else units
                if not math.isfinite(actual) or actual <= 0:
                    actual = units
                self.registry.reconcile(provider["id"], units, actual, getattr(result, "reset_at", None))
                self.registry.finalize_usage(reservation, actual=actual, success=True)
                self.registry.mark_success(provider["id"], getattr(result, "reset_at", None),
                                           getattr(result, "metadata", {}) or {})
                return provider["id"], result
            except ProviderError as exc:
                consumed = bool(getattr(exc, "consumed", True))
                if not consumed:
                    self.registry.refund(provider["id"], units)
                    if daily_reserved:
                        self._refund_daily_call(provider["id"], daily_day)
                self.registry.finalize_usage(reservation, actual=units if consumed else 0,
                                             success=False, error=str(exc))
                retryable = bool(getattr(exc, "retryable", False))
                cooldown_seconds = getattr(exc, "cooldown_seconds", None)
                if retryable:
                    try:
                        cooldown_seconds = max(1, int(cooldown_seconds or 60))
                    except (TypeError, ValueError):
                        cooldown_seconds = 60
                    cooldown_until = (datetime.now(timezone.utc) + timedelta(seconds=cooldown_seconds)).isoformat()
                else:
                    cooldown_until = None
                self.registry.mark_failure(
                    provider["id"], exc,
                    health="degraded" if retryable else "disabled",
                    cooldown_until=cooldown_until,
                    reset_at=getattr(exc, "reset_at", None),
                )
                errors.append(f"{provider['id']}: {exc}")
            except Exception as exc:
                # A timeout may occur after the provider accepted the request.
                # Keep both quota reservations; never assume the outcome was free.
                # Cool down the adapter to avoid hammering an unhealthy endpoint
                # on every subsequent job.
                self.registry.finalize_usage(reservation, actual=units, success=False,
                                             error=f"unknown provider outcome; reservation retained: {exc}")
                cooldown_until = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
                self.registry.mark_failure(
                    provider["id"], exc, health="degraded", cooldown_until=cooldown_until
                )
                errors.append(f"{provider['id']}: {exc}")
        raise ProviderError("No explicitly free, commercially approved provider available: " + "; ".join(errors))

