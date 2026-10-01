from dataclasses import dataclass, field


@dataclass
class ScriptClaim:
    text: str
    source_ids: list[str] = field(default_factory=list)
    fact_ids: list[str] = field(default_factory=list)


@dataclass
class ScriptDraft:
    content_id: str
    title: str
    hook: str
    narration: str
    outro: str
    estimated_seconds: int
    source_fact_ids: list[str] = field(default_factory=list)
    source_ids: list[str] = field(default_factory=list)
    claims: list[ScriptClaim] = field(default_factory=list)
    angle: str = "recap"
    spoiler_level: int = 1
    provider_id: str | None = None
    revision: int = 0
