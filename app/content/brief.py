from dataclasses import dataclass, field


@dataclass
class ContentBrief:
    content_id: str
    format: str
    topic: str
    hook: str
    angle: str
    target_seconds: int
    spoiler_level: int
    required_facts: list[dict] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)


def brief_from_item(item: dict, facts: list[dict]) -> ContentBrief:
    content_type = item["type"]
    if content_type == "chapter_summary":
        fmt = "manga_short"
        angle = "complete chapter recap"
    elif content_type == "episode_summary":
        fmt = "anime_short"
        angle = "complete episode recap"
    else:
        fmt = "short"
        angle = "key development"

    title = item.get("title") or "Latest development"
    meta = item.get("metadata_json")
    if isinstance(meta, str):
        import json
        meta = json.loads(meta or "{}")
    else:
        meta = meta or {}
    intel = meta.get("content_intelligence") or {}
    content_angle = meta.get("content_angle")
    if content_angle and content_angle != "recap":
        angle = content_angle
    elif not content_angle and intel.get("primary_angle"):
        # Legacy items did not persist a format-specific angle.
        angle = intel["primary_angle"]
    return ContentBrief(
        content_id=item["id"],
        format=fmt,
        topic=title,
        hook=f"Here’s what just happened in {title}.",
        angle=angle,
        target_seconds=50,
        spoiler_level=item.get("spoiler_level", 1),
        required_facts=facts,
        exclusions=["invented dialogue", "unsupported events", "false quotations"],
    )
