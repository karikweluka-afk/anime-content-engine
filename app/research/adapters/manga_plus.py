import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser

import httpx

from app.database.database import connect
from app.research.base import SourceAdapter
from app.research.models import ReleaseEvent


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "canvas", "template"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in self.SKIP:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag.lower() in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            value = " ".join(data.split())
            if value:
                self.parts.append(value)


class MangaPlusTitleAdapter(SourceAdapter):
    """Monitor an official MANGA Plus title page for its latest chapter."""

    def __init__(self, name, url, medium, series_id, series_title, emit_initial=False, required_official_sources=1):
        if medium != "manga":
            raise ValueError("MANGA Plus title adapter only supports manga")
        self.name = name
        self.url = url
        self.medium = medium
        self.series_id = series_id
        self.series_title = series_title
        self.emit_initial = bool(emit_initial)
        self.required_official_sources = max(1, int(required_official_sources))
        self.state_key = f"mangaplus:{name}"

    def _load(self):
        with connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM monitor_state WHERE adapter_id=?", (self.state_key,)
            ).fetchone()
        return json.loads(row["state_json"]) if row else {}

    def _save(self, state):
        with connect() as conn:
            conn.execute(
                """INSERT INTO monitor_state(adapter_id,state_json,updated_at)
                   VALUES(?,?,datetime('now'))
                   ON CONFLICT(adapter_id) DO UPDATE SET state_json=excluded.state_json,
                   updated_at=excluded.updated_at""",
                (self.state_key, json.dumps(state, sort_keys=True)),
            )

    @staticmethod
    def _parse_latest(text):
        # MANGA Plus title pages render entries such as:
        # #1194 · Sep 27, 2026 Chapter 1194: All Things Are In Flux
        matches = list(re.finditer(
            r"#(\d+(?:\.\d+)?)\s*[·•]\s*([A-Za-z]{3,9}\.?\s+\d{1,2}(?:,\s*\d{4})?)",
            text,
        ))
        if not matches:
            # Some locales/pages omit the date separator. Fall back to the
            # highest explicit chapter number while avoiding UI counters.
            nums = [float(x) for x in re.findall(r"(?i)\bchapter\s+(\d+(?:\.\d+)?)\b", text)]
            if not nums:
                return None, None
            n = max(nums)
            return (int(n) if n.is_integer() else n), None

        best = max(matches, key=lambda m: float(m.group(1)))
        raw_number = float(best.group(1))
        number = int(raw_number) if raw_number.is_integer() else raw_number
        raw_date = best.group(2).replace(".", "")
        try:
            if "," in raw_date:
                published = datetime.strptime(raw_date, "%b %d, %Y").replace(tzinfo=timezone.utc)
            else:
                published = datetime.strptime(raw_date, "%b %d").replace(
                    year=datetime.now(timezone.utc).year, tzinfo=timezone.utc
                )
        except ValueError:
            published = None
        return number, published

    async def poll(self):
        async with httpx.AsyncClient(
            timeout=30, headers={"User-Agent": "AnimeContentEngine/1.0"}
        ) as client:
            response = await client.get(self.url)
            response.raise_for_status()

        parser = _TextParser()
        parser.feed(response.text)
        text = " ".join(parser.parts)
        number, published = self._parse_latest(text)
        if number is None:
            return []

        state = self._load()
        previous = state.get("last_number")
        state["last_number"] = number
        state["next_poll_observed_at"] = datetime.now(timezone.utc).isoformat()
        self._save(state)

        if previous is None and not self.emit_initial:
            return []
        if previous is not None and number <= previous:
            return []

        return [
            ReleaseEvent(
                source=self.name,
                external_id=f"{self.series_id}:chapter:{number}",
                medium="manga",
                series_id=self.series_id,
                series_title=self.series_title,
                event_type="chapter",
                number=number,
                title=f"{self.series_title} Chapter {number}",
                url=self.url,
                published_at=published,
                metadata={
                    "source_role": "official_release_title_page",
                    "source_confidence": 1.0,
                    "provider": "manga_plus",
                    "title_page_url": self.url,
                    "required_official_sources": self.required_official_sources,
                },
            )
        ]
