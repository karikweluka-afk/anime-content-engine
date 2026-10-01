
import json
from app.database import database
from app.content.music_catalog import CharacterProfile, CharacterStore, MusicDirector
from app.content.music_instruments import choose_instruments

def setup(tmp_path):
    database.DEFAULT_DB=tmp_path/'db.sqlite'
    database.initialize()

def test_instruments_follow_personality(tmp_path):
    plan=choose_instruments("battle-hungry, aggressive, dominant", "exhilarated", "violent steel", "")
    assert "distorted electric guitar" in plan.primary
    assert "aggressive drums" in plan.primary
    assert "delicate piano" in plan.excluded

def test_quiet_tragic_character_gets_different_palette():
    plan=choose_instruments("restrained, stoic", "grief and loneliness", "moonlit shadows", "sacrifice and loss")
    assert "piano" in plan.primary
    assert "cello" in plan.primary
    assert "aggressive drums" not in plan.primary

def test_director_brief_contains_instrumentation():
    p=CharacterProfile("Kenpachi","Bleach","battle-hungry and aggressive","seeks stronger fights",emotional_state="exhilarated",aesthetic="violent steel")
    b=MusicDirector().brief(p)
    assert b["instrumentation"]["primary"]
    assert "Primary instruments:" in b["instrumentation_prompt"]
    assert "Avoid:" in b["instrumentation_prompt"]

def test_character_store_persists_derived_instruments(tmp_path):
    setup(tmp_path)
    p=CharacterProfile("Itachi","Naruto","restrained and stoic","sacrifice and loss",emotional_state="grief",aesthetic="moonlit")
    CharacterStore().upsert(p)
    row=CharacterStore().get("Itachi","Naruto")
    assert json.loads(row["primary_instruments_json"])
    assert json.loads(row["excluded_instruments_json"])

def test_character_update_preserves_or_derives_instrumentation(tmp_path):
    setup(tmp_path)
    store=CharacterStore()
    p=CharacterProfile("Gojo","JJK","arrogant and flamboyant","overwhelming power",emotional_state="confident")
    store.upsert(p)
    p2=CharacterProfile("Gojo","JJK","arrogant and flamboyant","overwhelming power",emotional_state="confident")
    store.upsert(p2)
    row=store.get("Gojo","JJK")
    assert "synth bass" in json.loads(row["primary_instruments_json"])
