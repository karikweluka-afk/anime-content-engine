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


class VizCatalogAdapter(SourceAdapter):
    """Monitor VIZ's official Shonen Jump catalog for configured series.

    One catalog request can monitor many manga series. The adapter extracts the
    `Latest: Chapter N` entry associated with each configured title and stores a
    persistent last-seen number per series. It does not download manga pages.
    """

    def __init__(self, name, url, series, emit_initial=False, required_official_sources=1):
        self.name = name
        self.url = url
        self.series = list(series)
        self.emit_initial = bool(emit_initial)
        self.required_official_sources = max(1, int(required_official_sources))
        self.state_key = f"viz-catalog:{name}"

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
    def _number(text):
        m = re.search(r"(?i)latest\s*:\s*chapter\s+(\d+(?:\.\d+)?)", text)
        if not m:
            return None
        value = float(m.group(1))
        return int(value) if value.is_integer() else value

    def _extract(self, text, title):
        # Keep the search window bounded so a similarly named later entry cannot
        # accidentally become the matched chapter.
        pattern = re.compile(re.escape(title), re.I)
        for match in pattern.finditer(text):
            window = text[match.start(): match.start() + 500]
            number = self._number(window)
            if number is not None:
                return number
        return None

    async def poll(self):
        async with httpx.AsyncClient(
            timeout=30, headers={"User-Agent": "AnimeContentEngine/1.0"}
        ) as client:
            response = await client.get(self.url)
            response.raise_for_status()

        parser = _TextParser()
        parser.feed(response.text)
        text = " ".join(parser.parts)
        state = self._load()
        changed = False
        events = []

        for item in self.series:
            number = self._extract(text, item["series_title"])
            if number is None:
                continue
            key = item["series_id"]
            previous = state.get(key)
            state[key] = number
            changed = True
            if previous is None and not self.emit_initial:
                continue
            if previous is not None and number <= previous:
                continue
            events.append(
                ReleaseEvent(
                    source=self.name,
                    external_id=f"{key}:chapter:{number}",
                    medium="manga",
                    series_id=key,
                    series_title=item["series_title"],
                    event_type="chapter",
                    number=number,
                    title=f"{item['series_title']} Chapter {number}",
                    url=self.url,
                    published_at=datetime.now(timezone.utc),
                    metadata={
                        "source_role": "official_release_catalog",
                        "source_confidence": 1.0,
                        "provider": "viz",
                        "catalog_url": self.url,
                    "required_official_sources": self.required_official_sources,
                    },
                )
            )
        if changed:
            self._save(state)
        return events
