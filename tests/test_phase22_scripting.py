import asyncio
import json
import pytest
from app.database.database import connect
from app.providers.base import ProviderResult
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.scripts.generator import ScriptEngine
from app.scripts.qa import validate_script
from app.research.collector import ResearchCollector


class StructuredProvider:
    def __init__(self, output):
        self.output = output
    async def execute(self, capability, payload):
        return ProviderResult(self.output, usage=1)


def _router(output):
    r = ProviderRegistry()
    r.register("llm", "llm", "mock", ["text_generation"], license_status="commercial_ok")
    r.set_capacity("llm", remaining=10, health="healthy")
    router = ResourceRouter(r)
    router.attach("llm", StructuredProvider(output))
    return router


def _content(source_id):
    with connect() as conn:
        conn.execute("""INSERT INTO release_events
            (id,dedupe_key,medium,series_id,series_title,event_type,number,title,metadata_json,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))""",
            ("ev", "m:s:chapter:1", "manga", "s", "One Piece", "chapter", 1, "Chapter 1", "{}"))
        conn.execute("""INSERT INTO release_event_sources(release_event_id,source_id) VALUES(?,?)""", ("ev", source_id))
        conn.execute("""INSERT INTO content_items
            (id,type,title,status,source_event_id,spoiler_level,metadata_json,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,datetime('now'),datetime('now'))""",
            ("content", "chapter_summary", "Chapter 1", "planned", "ev", 1, "{}"))


def test_structured_script_is_persisted_with_claims_and_evidence():
    sid = ResearchCollector().store("official", "https://example.test/ch1", "Chapter report", "The hero awakens a new power and defeats the enemy. This changes the balance of the fight immediately. The release establishes a major shift in the confrontation and shows that the previous strategy is no longer enough. The new development also changes what the characters must deal with next. The ending leaves the conflict in a more dangerous position and makes the next chapter important.")
    _content(sid)
    output = json.dumps({
        "title": "The New Power Changes Everything",
        "hook": "The hero just awakened a new power.",
        "narration": "The hero awakens a new power and defeats the enemy. This changes the balance of the fight immediately. The release establishes a major shift in the confrontation and shows that the previous strategy is no longer enough. The new development also changes what the characters must deal with next. The ending leaves the conflict in a more dangerous position and makes the next chapter important.",
        "outro": "The next chapter now has a very different conflict.",
        "claims": [
            {"text": "The hero awakens a new power and defeats the enemy.", "source_ids": [sid], "fact_ids": [], "evidence": [{"source_id": sid, "quote": "The hero awakens a new power and defeats the enemy."}]},
            {"text": "This changes the balance of the fight immediately.", "source_ids": [sid], "fact_ids": [], "evidence": [{"source_id": sid, "quote": "This changes the balance of the fight immediately."}]},
            {"text": "The release establishes a major shift in the confrontation and shows that the previous strategy is no longer enough.", "source_ids": [sid], "fact_ids": [], "evidence": [{"source_id": sid, "quote": "The release establishes a major shift in the confrontation and shows that the previous strategy is no longer enough."}]},
            {"text": "The new development also changes what the characters must deal with next.", "source_ids": [sid], "fact_ids": [], "evidence": [{"source_id": sid, "quote": "The new development also changes what the characters must deal with next."}]},
            {"text": "The ending leaves the conflict in a more dangerous position and makes the next chapter important.", "source_ids": [sid], "fact_ids": [], "evidence": [{"source_id": sid, "quote": "The ending leaves the conflict in a more dangerous position and makes the next chapter important."}]},
        ],
    })
    result = asyncio.run(ScriptEngine(_router(output)).generate({"id": "content"}))
    assert result["evidence_complete"] is True
    with connect() as conn:
        row = conn.execute("SELECT claims_json,source_ids_json,angle FROM script_drafts WHERE id=?", (result["draft_id"],)).fetchone()
        claims = conn.execute("SELECT COUNT(*) AS n FROM script_claims WHERE script_draft_id=?", (result["draft_id"],)).fetchone()["n"]
    assert json.loads(row["source_ids_json"]) == [sid]
    assert len(json.loads(row["claims_json"])) == 5
    assert row["angle"] == "complete chapter recap"
    assert claims == 5


def test_unknown_evidence_id_is_rejected():
    sid = ResearchCollector().store("official", "https://example.test/ch1", "Chapter report", "The hero awakens a new power.")
    _content(sid)
    output = json.dumps({
        "title": "Bad evidence",
        "hook": "Hook",
        "narration": "The hero awakens a new power and the story changes dramatically.",
        "outro": "Why it matters.",
        "claims": [{"text": "The hero awakens a new power.", "source_ids": ["not-a-real-source"], "fact_ids": []}],
    })
    with pytest.raises(RuntimeError, match="unknown source"):
        asyncio.run(ScriptEngine(_router(output)).generate({"id": "content"}))


def test_script_qa_rejects_leaked_citation_markers():
    text = "The hero awakens a new power. " * 20
    result = validate_script(text, 50)
    assert result.approved
    leaked = validate_script("The hero awakens a new power [S1]. " * 20, 50)
    assert not leaked.approved
    assert "citation markers leaked into narration" in leaked.issues

@pytest.mark.asyncio
async def test_production_gate_rejects_unverified_script(tmp_path, monkeypatch):
    from app.workflow.handlers import Workflow
    from app.providers.tts.mock import MockTTS
    from app.providers.image.mock import MockImage
    from app.providers.base import ProviderResult

    class MediaRouter:
        async def execute(self, capability, payload, **kwargs):
            if capability == "speech_synthesis":
                return "tts", await MockTTS().execute(capability, payload)
            if capability == "image_generation":
                return "image", await MockImage().execute(capability, payload)
            raise AssertionError(capability)

    with connect() as conn:
        conn.execute("""INSERT INTO content_items
            (id,type,title,status,priority,metadata_json,created_at,updated_at)
            VALUES('c','big_moment','Test','scripted',50,?,datetime('now'),datetime('now'))""", (json.dumps({"script_evidence_complete": False}),))
        conn.execute("""INSERT INTO script_drafts
            (id,content_id,revision,title,narration,estimated_seconds,created_at)
            VALUES('d','c',1,'Test','A sufficiently long script.',50,datetime('now'))""")
    monkeypatch.setenv("REQUIRE_SCRIPT_EVIDENCE", "1")
    wf = Workflow(MediaRouter(), work_dir=str(tmp_path))
    with pytest.raises(RuntimeError, match="evidence gate"):
        await wf.produce_short({"payload": {"content_id": "c", "draft_id": "d"}})


def test_recap_brief_does_not_inherit_focused_event_angle():
    from app.content.brief import brief_from_item
    item = {
        "id": "recap-1", "type": "chapter_summary", "title": "Chapter 1",
        "spoiler_level": 2,
        "metadata_json": json.dumps({
            "content_angle": "recap",
            "content_intelligence": {"primary_angle": "fight"},
        }),
    }
    brief = brief_from_item(item, [])
    assert brief.angle == "complete chapter recap"


def test_focused_brief_uses_persisted_content_angle():
    from app.content.brief import brief_from_item
    item = {
        "id": "moment-1", "type": "big_moment", "title": "Fight Breakdown",
        "spoiler_level": 2,
        "metadata_json": json.dumps({
            "content_angle": "fight",
            "content_intelligence": {"primary_angle": "fight"},
        }),
    }
    brief = brief_from_item(item, [])
    assert brief.angle == "fight"
