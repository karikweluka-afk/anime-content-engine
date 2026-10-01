import json


def build_script_prompt(brief, research_package):
    facts = research_package.get("facts", [])
    sources = research_package.get("event", {}).get("sources", [])
    source_lines = "\n".join(
        f"- S{idx}: id={s['id']} | title={s.get('title') or ''} | url={s.get('url') or ''}"
        for idx, s in enumerate(sources, 1)
    ) or "- No external source records were collected."
    fact_lines = "\n".join(
        f"- F{idx}: id={f.get('id','')} | {f['subject']} | {f['predicate']} | {f['object']} | confidence={f.get('confidence',0)}"
        for idx, f in enumerate(facts, 1)
    ) or "- No structured facts were extracted. Use source evidence only and keep claims conservative."

    schema = {
        "title": "short title",
        "hook": "one-sentence hook",
        "narration": "complete spoken narration, without citation markers",
        "outro": "one-sentence significance/payoff",
        "claims": [
            {"text": "claim in the narration", "source_ids": ["source UUID"], "fact_ids": ["fact UUID"]}
        ]
    }
    return f"""
Create a fact-grounded YouTube Short script about: {brief.topic}

CONTENT MODE
- Format: {brief.format}
- Angle: {brief.angle}
- Target duration: {brief.target_seconds} seconds (acceptable range: 30-60 seconds unless the supplied target says otherwise)
- Spoiler level: {brief.spoiler_level}

EDITORIAL RULES
- Start immediately with the strongest supported hook.
- For a focused angle, prioritize that development rather than recapping the entire release.
- For a recap, cover the release chronologically and finish with why it matters.
- Every material factual claim MUST be traceable to at least one supplied source_id or fact_id.
- Never invent dialogue, thoughts, motivations, powers, events, dates, identities, outcomes, or quotations.
- Do not cite a source that does not support the claim.
- Do not mention research, sources, AI, prompts, or these instructions in the narration.
- No citation markers such as [S1] may appear in the spoken narration.
- Avoid filler, greetings, and generic calls to action.
- Do not reveal information beyond the requested spoiler level unless required to explain the selected angle.

AVAILABLE SOURCES
{source_lines}

AVAILABLE FACTS
{fact_lines}

Return ONLY valid JSON matching this schema:
{json.dumps(schema, ensure_ascii=False)}
""".strip()
