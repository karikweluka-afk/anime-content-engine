"""Deterministic, non-spammy YouTube metadata assembly."""
from dataclasses import dataclass, asdict
import re


@dataclass
class VideoMetadata:
    title: str
    description: str
    tags: list[str]
    privacy_status: str = "private"
    category_id: str = "24"
    made_for_kids: bool = False
    contains_synthetic_media: bool = False
    thumbnail_path: str | None = None

    @property
    def privacy(self):
        return self.privacy_status

    def to_dict(self):
        return asdict(self)


def _clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _bounded_title(value, fallback=""):
    title = _clean(value) or _clean(fallback) or "Anime story breakdown"
    if len(title) <= 100:
        return title
    shortened = title[:97].rsplit(" ", 1)[0].rstrip(" ,:-")
    return (shortened or title[:97]).rstrip() + "…"


def _tags(values):
    result, seen = [], set()
    for value in values:
        tag = _clean(value)
        if not tag:
            continue
        tag = tag[:30].strip()
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            result.append(tag)
        if len(result) >= 15:
            break
    return result


def build_video_metadata(*, title, fallback_title="", hook="", summary="", series="", medium="anime",
                         angle="", tags=None, privacy="private", category_id="24",
                         made_for_kids=False, contains_synthetic_media=False, is_short=False,
                         thumbnail_path=None):
    """Create upload metadata from verified content fields without keyword stuffing."""
    final_title = _bounded_title(title, fallback_title)
    series = _clean(series)
    medium = _clean(medium).lower()
    if medium == "music" and not any(term in final_title.casefold() for term in ("music", "instrumental", "soundtrack", "theme", "mix")):
        final_title = _bounded_title(f"{final_title} — Original Dark Anime Instrumental")
    angle = _clean(angle).replace("_", " ")
    description_parts = []
    if hook:
        description_parts.append(_clean(hook))
    if summary:
        description_parts.append(_clean(summary))
    if series:
        description_parts.append(f"Series: {series}.")
    if angle:
        description_parts.append(f"Focus: {angle}.")
    if medium == "music":
        description_parts.append("Subscribe to Anime Villain for more original dark anime music and instrumental mixes.")
    else:
        description_parts.append("Subscribe to Anime Villain for more original anime and manga breakdowns.")
    hashtags = ["#AnimeVillain"]
    if medium == "manga":
        hashtags.append("#Manga")
    elif medium == "music":
        hashtags.append("#AnimeMusic")
    else:
        hashtags.append("#Anime")
    if is_short:
        hashtags.append("#Shorts")
    description_parts.append(" ".join(hashtags))
    description = "\n\n".join(part for part in description_parts if part)[:5000]

    inferred_tags = list(tags or [])
    if series:
        inferred_tags.append(series)
    inferred_tags.append("anime villain")
    if medium == "manga":
        inferred_tags.extend(["manga shorts" if is_short else "manga", "manga recap"])
    elif medium == "music":
        inferred_tags.extend(["anime music", "dark anime music"])
    else:
        inferred_tags.extend(["anime shorts" if is_short else "anime", "anime recap"])
    if angle:
        inferred_tags.append(angle)
    return VideoMetadata(
        title=final_title, description=description, tags=_tags(inferred_tags),
        privacy_status=privacy, category_id=str(category_id), made_for_kids=bool(made_for_kids),
        contains_synthetic_media=bool(contains_synthetic_media),
        thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
    )
