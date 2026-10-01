import json, uuid, sqlite3, time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from app.database.database import connect

@dataclass
class CharacterProfile:
    character: str
    anime: str
    personality: str
    story: str
    relationships: str = ''
    emotional_state: str = ''
    aesthetic: str = ''
    musical_direction: str = ''
    primary_instruments: list[str] | None = None
    supporting_instruments: list[str] | None = None
    textures: list[str] | None = None
    excluded_instruments: list[str] | None = None
    tags: list[str] | None = None

class CharacterStore:
    def upsert(self, profile: CharacterProfile):
        last = None
        for attempt in range(5):
            try:
                return self._upsert_once(profile)
            except sqlite3.OperationalError as exc:
                last = exc
                if "locked" not in str(exc).lower() or attempt == 4:
                    raise
                time.sleep(0.03 * (2 ** attempt))
        raise last
    def _upsert_once(self, profile: CharacterProfile):
        from app.content.music_instruments import choose_instruments
        plan = choose_instruments(profile.personality, profile.emotional_state, profile.aesthetic, profile.story)
        # Explicit character-level instrumentation always wins. Personality-derived
        # instrumentation fills only fields the character profile left unset.
        if profile.primary_instruments is None: profile.primary_instruments = list(plan.primary)
        if profile.supporting_instruments is None: profile.supporting_instruments = list(plan.supporting)
        if profile.textures is None: profile.textures = list(plan.textures)
        if profile.excluded_instruments is None: profile.excluded_instruments = list(plan.excluded)
        now=datetime.now(timezone.utc).isoformat(); pid=str(uuid.uuid4())
        with connect() as c:
            row=c.execute('SELECT id FROM character_profiles WHERE character=? AND anime=?',(profile.character,profile.anime)).fetchone()
            if row:
                c.execute('''UPDATE character_profiles SET personality=?,story=?,relationships=?,emotional_state=?,aesthetic=?,musical_direction=?,primary_instruments_json=?,supporting_instruments_json=?,textures_json=?,excluded_instruments_json=?,tags_json=?,updated_at=? WHERE id=?''',
                    (profile.personality,profile.story,profile.relationships,profile.emotional_state,profile.aesthetic,profile.musical_direction,json.dumps(profile.primary_instruments or []),json.dumps(profile.supporting_instruments or []),json.dumps(profile.textures or []),json.dumps(profile.excluded_instruments or []),json.dumps(profile.tags or []),now,row['id']))
                return row['id']
            c.execute('''INSERT INTO character_profiles(id,character,anime,personality,story,relationships,emotional_state,aesthetic,musical_direction,primary_instruments_json,supporting_instruments_json,textures_json,excluded_instruments_json,tags_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (pid,profile.character,profile.anime,profile.personality,profile.story,profile.relationships,profile.emotional_state,profile.aesthetic,profile.musical_direction,json.dumps(profile.primary_instruments or []),json.dumps(profile.supporting_instruments or []),json.dumps(profile.textures or []),json.dumps(profile.excluded_instruments or []),json.dumps(profile.tags or []),now,now))
        return pid
    def get(self, character, anime):
        with connect() as c:
            r=c.execute('SELECT * FROM character_profiles WHERE character=? AND anime=?',(character,anime)).fetchone()
        return dict(r) if r else None

class MusicDirector:
    def brief(self, profile: CharacterProfile, title=None, duration=180):
        from app.content.music_instruments import choose_instruments
        derived=choose_instruments(profile.personality, profile.emotional_state, profile.aesthetic, profile.story)
        plan=type(derived)(
            tuple(profile.primary_instruments or derived.primary),
            tuple(profile.supporting_instruments or derived.supporting),
            tuple(profile.textures or derived.textures),
            tuple(profile.excluded_instruments or derived.excluded),
            derived.rationale if not profile.primary_instruments else 'Explicit character instrumentation profile selected; personality-derived defaults used only for missing fields.'
        )
        direction=profile.musical_direction or 'derive the sound from the character personality and emotional state; avoid genre-first decisions'
        instrument_text=(f"Primary instruments: {', '.join(plan.primary)}. Supporting: {', '.join(plan.supporting)}. "
                         f"Textures: {', '.join(plan.textures)}. Avoid: {', '.join(plan.excluded)}. "
                         f"Instrumentation rationale: {plan.rationale}")
        theme=f"{profile.character}: {profile.emotional_state or profile.personality}"
        return {
            'title': title or f"{profile.character} — {profile.anime}",
            'character': profile.character, 'anime': profile.anime,
            'theme': theme, 'lyrics_direction': f"Tell an original story inspired by {profile.character}'s conflict, motivations and emotional state without quoting canon dialogue.",
            'musical_direction': direction, 'instrumentation': plan.to_dict(), 'instrumentation_prompt': instrument_text, 'duration_seconds': int(duration)
        }
