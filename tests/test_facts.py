from app.database.database import initialize
from app.research.facts import FactStore, Fact, Evidence
from app.research.crosscheck import crosscheck


def test_fact_store_and_crosscheck(tmp_path, monkeypatch):
    import app.database.database as database
    db = tmp_path / "facts.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    monkeypatch.setattr("app.research.facts.connect", lambda: database.connect(db))
    initialize(db)

    store = FactStore()
    store.add(Fact(
        subject="Character",
        predicate="appears_in",
        object="Episode 1",
        confidence=0.9,
        evidence=[Evidence("source-1", "Character appears in Episode 1", confidence=0.9)]
    ))

    assert len(store.for_subject("Character")) == 1

    result = crosscheck([
        {"value": "Episode 1", "source_id": "a"},
        {"value": "Episode 1", "source_id": "b"},
        {"value": "Episode 2", "source_id": "c"},
    ])
    assert result.consensus == "Episode 1"
    assert result.confidence == 2 / 3
    assert result.conflicting_sources == ["c"]
