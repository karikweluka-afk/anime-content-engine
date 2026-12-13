import json
import re
from app.providers.router import ResourceRouter
from app.research.package import ResearchPackageBuilder
from app.content.brief import brief_from_item
from app.scripts.prompts import build_script_prompt
from app.scripts.qa import validate_script, estimate_seconds


def _parse_json_output(output):
    if isinstance(output, dict):
        return output
    text = str(output or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _significant_tokens(text):
    stop = {"the","and","that","this","with","from","they","their","about","into","while","what","when","where","which","for","are","was","were","has","have","had","will","then","than","just","very","more","most","also","been","being","because","chapter","episode"}
    return {t.lower() for t in re.findall(r"[a-zA-Z0-9]+", text) if len(t) >= 4 and t.lower() not in stop}


def _claims_from_plaintext(narration, sources):
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", narration.strip()) if x.strip()]
    claims = []
    source_tokens = {s["id"]: _significant_tokens((s.get("title") or "") + " " + (s.get("raw_text") or "")) for s in sources}
    for sentence in sentences:
        tokens = _significant_tokens(sentence)
        ranked = sorted(((len(tokens & toks), sid) for sid, toks in source_tokens.items()), reverse=True)
        best = [sid for score, sid in ranked if score > 0]
        claims.append({"text": sentence, "source_ids": best[:2], "fact_ids": []})
    return claims


def _deterministic_fallback(brief, package):
    """Safe fallback when a provider returns unusable structured output.

    It only restates supplied evidence; it never invents plot facts.
    """
    facts = package.get("facts", [])
    sources = package.get("event", {}).get("sources", [])
    source_ids = [s["id"] for s in sources]
    claims = []
    for fact in facts[:6]:
        evidence = [
            {"source_id": item.get("source_id"), "quote": item.get("quote")}
            for item in (fact.get("evidence") or [])
            if item.get("source_id") and item.get("quote")
        ]
        source_ids = sorted({item["source_id"] for item in evidence})
        if not evidence:
            continue
        claims.append({
            "text": f"{fact['subject']} {fact['predicate']} {fact['object']}.",
            "source_ids": source_ids,
            "fact_ids": [fact.get("id")] if fact.get("id") else [],
            "evidence": evidence,
        })
    narration = " ".join(c["text"] for c in claims)
    if not narration:
        narration = f"The latest release of {brief.topic} has been published."
    return {"title": brief.topic, "hook": brief.hook, "narration": narration, "outro": "That is why this development matters.", "claims": claims, "fallback": True}


async def generate_script(job, router: ResourceRouter):
    content_id = job["payload"]["content_id"]
    from app.database.database import connect
    with connect() as conn:
        item = conn.execute("SELECT * FROM content_items WHERE id=?", (content_id,)).fetchone()
    if not item:
        raise KeyError(content_id)
    item = dict(item)
    package = ResearchPackageBuilder().build_for_event(item["source_event_id"])
    facts = package["facts"]
    brief = brief_from_item(item, facts)
    meta = json.loads(item.get("metadata_json") or "{}")
    intel = meta.get("content_intelligence") or {}
    # Each focused Short keeps its own selected angle; the release-level
    # primary angle is only a fallback for legacy items without one.
    selected_angle = meta.get("content_angle")
    if selected_angle and selected_angle != "recap":
        brief.angle = str(selected_angle)
    elif not selected_angle and intel.get("primary_angle"):
        brief.angle = intel["primary_angle"]
    # The planner stores a per-angle spoiler level on the content item.
    # Do not overwrite it with the release's highest spoiler classification.
    if item.get("spoiler_level") is not None:
        brief.spoiler_level = int(item["spoiler_level"])
    elif intel.get("spoiler_level") is not None:
        brief.spoiler_level = int(intel["spoiler_level"])
    prompt = build_script_prompt(brief, package)
    from app.analytics.feedback import FeedbackEngine
    feedback_guidance = FeedbackEngine(
        min_samples=int(__import__("os").getenv("FEEDBACK_MIN_SAMPLES", "3"))
    ).guidance_for(
        content_type=item.get("type"), medium=meta.get("medium"),
        series=meta.get("series_title"),
    )
    if feedback_guidance:
        prompt += (
            "\n\nCHANNEL PERFORMANCE LEARNING (use as editorial guidance, not as facts):\n"
            + "\n".join(f"- {directive}" for directive in feedback_guidance)
            + "\nKeep claims evidence-grounded. Do not add filler or repeat a formula mechanically."
        )
    provider_id, result = await router.execute(
        "text_generation",
        {"prompt": prompt, "temperature": 0.35, "max_tokens": 1200, "job_id": f"script:{content_id}", "content_id": content_id},
        commercial_only=True,
    )
    parsed = _parse_json_output(result.output)
    sources = package.get("event", {}).get("sources", [])
    raw_output = str(result.output or "").strip()
    structured = bool(parsed and parsed.get("narration") and parsed.get("claims"))
    if not parsed and raw_output:
        parsed = {"title": brief.topic, "hook": brief.hook, "narration": raw_output, "outro": "That is why this development matters."}
        structured = False
    elif not parsed or not parsed.get("narration"):
        parsed = _deterministic_fallback(brief, package)
        structured = True
    if not structured:
        # Backward-compatible provider response: retain the narration but build
        # an auditable lexical evidence map. This is marked incomplete when a
        # sentence has no supporting source and the publication gate can reject it.
        parsed["claims"] = _claims_from_plaintext(parsed["narration"], sources)
        parsed["legacy_unstructured"] = True
    allowed_sources = {s["id"] for s in sources}
    allowed_facts = {f.get("id") for f in facts if f.get("id")}
    claims = parsed.get("claims") or []
    if not isinstance(claims, list):
        claims = []
        parsed["claims"] = claims
    # Provider outputs may refer to source/fact IDs. Unknown IDs are rejected;
    # this prevents an LLM from fabricating evidence identifiers.
    if parsed.get("legacy_unstructured"):
        # Legacy plain-text provider responses cannot prove claim-level support.
        # Validate the prose itself, persist the partial evidence map, and mark
        # evidence_complete=false unless every claim is actually mapped. The
        # production evidence gate is responsible for rejecting such drafts.
        qa = validate_script(parsed.get("narration", ""), brief.target_seconds)
    else:
        qa = validate_script(parsed.get("narration", ""), brief.target_seconds, claims=claims, source_ids=allowed_sources, fact_ids=allowed_facts, source_texts={s["id"]: s.get("raw_text", "") for s in sources})
    evidence_complete = bool(claims) and not parsed.get("legacy_unstructured", False) and all(isinstance(c, dict) and (c.get("source_ids") or c.get("fact_ids")) and c.get("evidence") for c in claims)
    if not qa.approved:
        raise RuntimeError("Script QA failed: " + "; ".join(qa.issues))
    return {
        "content_id": content_id,
        "provider_id": provider_id,
        "title": parsed.get("title") or brief.topic,
        "hook": parsed.get("hook") or brief.hook,
        "narration": parsed["narration"],
        "outro": parsed.get("outro") or "That is why this development matters.",
        "estimated_seconds": estimate_seconds(parsed["narration"]),
        "source_ids": sorted({sid for c in claims for sid in c.get("source_ids", [])}),
        "fact_ids": sorted({fid for c in claims for fid in c.get("fact_ids", [])}),
        "claims": claims,
        "angle": brief.angle,
        "spoiler_level": brief.spoiler_level,
        "qa_score": qa.score,
        "qa_issues": qa.issues,
        "evidence_complete": evidence_complete,
        "feedback_guidance": feedback_guidance,
    }
