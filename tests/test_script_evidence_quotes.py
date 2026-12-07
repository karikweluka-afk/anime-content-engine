import asyncio
from app.scripts.qa import validate_script


def test_script_qa_rejects_claim_without_verifiable_quote():
    narration = "The hero awakens a powerful new ability and defeats the enemy. " * 8
    claim = {
        "text": "The hero awakens a powerful new ability and defeats the enemy.",
        "source_ids": ["source-1"],
        "fact_ids": [],
        "evidence": [{"source_id": "source-1", "quote": "a quote that is not in the source"}],
    }
    result = validate_script(
        narration,
        50,
        claims=[claim] * 8,
        source_ids=["source-1"],
        fact_ids=[],
        source_texts={"source-1": "The hero is standing in the field."},
    )
    assert not result.approved
    assert any("not present" in issue for issue in result.issues)


def test_script_qa_rejects_unmapped_narration_sentence():
    narration = "The hero awakens a new power. The enemy retreats. " * 8
    claim = {
        "text": "The hero awakens a new power.",
        "source_ids": ["source-1"],
        "fact_ids": [],
        "evidence": [{"source_id": "source-1", "quote": "The hero awakens a new power."}],
    }
    result = validate_script(
        narration,
        50,
        claims=[claim] * 8,
        source_ids=["source-1"],
        fact_ids=[],
        source_texts={"source-1": "The hero awakens a new power."},
    )
    assert not result.approved
    assert any("does not cover every narration sentence" in issue for issue in result.issues)


def test_script_qa_rejects_malformed_claim_evidence_without_crashing():
    narration = "The hero awakens a new power and defeats the enemy. " * 8
    malformed = {
        "text": "The hero awakens a new power and defeats the enemy.",
        "source_ids": [{"forged": "id"}],
        "fact_ids": [],
        "evidence": ["not-an-object"],
    }
    result = validate_script(
        narration,
        50,
        claims=[malformed] * 8,
        source_ids=["source-1"],
        fact_ids=[],
        source_texts={"source-1": narration},
    )
    assert not result.approved
    assert any("must contain strings" in issue for issue in result.issues)
    assert any("not an object" in issue for issue in result.issues)
