import json
import uuid
from datetime import datetime, timezone
from app.database.database import connect
from app.scripts.handler import generate_script


class ScriptEngine:
    """Generates, evidence-validates, and persistently versions scripts."""
    def __init__(self, router):
        self.router = router

    async def generate(self, content_item):
        result = await generate_script({"payload":{"content_id":content_item["id"]}}, self.router)
        with connect() as conn:
            row=conn.execute("SELECT COALESCE(MAX(revision),0)+1 AS revision FROM script_drafts WHERE content_id=?",(content_item["id"],)).fetchone()
            revision=row['revision']
            draft_id=str(uuid.uuid4())
            conn.execute("""INSERT INTO script_drafts
                (id,content_id,revision,title,narration,estimated_seconds,provider_id,qa_score,
                 source_fact_ids_json,source_ids_json,claims_json,angle,spoiler_level,hook,outro,qa_issues_json,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (draft_id,content_item['id'],revision,result['title'],result['narration'],result['estimated_seconds'],result['provider_id'],result['qa_score'],
                 json.dumps(result.get('fact_ids',[])),json.dumps(result.get('source_ids',[])),json.dumps(result.get('claims',[])),result.get('angle','recap'),result.get('spoiler_level',1),result.get('hook',''),result.get('outro',''),json.dumps(result.get('qa_issues',[])),datetime.now(timezone.utc).isoformat()))
            for idx, claim in enumerate(result.get("claims", [])):
                conn.execute("""INSERT INTO script_claims
                    (id,script_draft_id,claim_index,claim_text,source_ids_json,fact_ids_json)
                    VALUES (?,?,?,?,?,?)""",
                    (str(uuid.uuid4()),draft_id,idx,claim.get("text", ""),json.dumps(claim.get("source_ids",[])),json.dumps(claim.get("fact_ids",[]))))
        result.update({"draft_id":draft_id,"revision":revision})
        return result
