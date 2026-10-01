import json
from urllib.parse import urlparse
from app.database.database import connect
from app.research.collector import ResearchCollector
from app.research.fact_extractor import FactExtractor
from app.research.source_fetcher import SourceFetcher
from app.providers.router import ResourceRouter


class ResearchEngine:
    """Build a grounded research package from search results and fetched sources.

    Search snippets are discovery evidence only. For each usable result we try
    to fetch the public page and extract its text. Failed fetches remain as
    clearly-labelled snippets rather than being silently treated as full source
    material. Facts are then extracted only against the collected source IDs.
    """
    def __init__(self, router: ResourceRouter, collector=None, fetcher=None, fact_extractor=None, max_sources=6):
        self.router = router
        self.collector = collector or ResearchCollector()
        self.fetcher = fetcher or SourceFetcher()
        self.fact_extractor = fact_extractor or FactExtractor(router)
        self.max_sources = max(1, int(max_sources))

    @staticmethod
    def _quality(url: str) -> str:
        host = (urlparse(url).hostname or "").lower()
        official_markers = ("viz.com", "mangaplus.shueisha.co.jp", "shonenjumpplus.com", "crunchyroll.com", "shonenjump.com", "kodansha.us", "kodansha.co.jp", "shueisha.co.jp")
        if any(host == d or host.endswith("." + d) for d in official_markers):
            return "official"
        if "anilist.co" in host:
            return "metadata"
        return "secondary"

    async def research(self, subject_id: str):
        with connect() as conn:
            event = conn.execute("SELECT * FROM release_events WHERE id=?", (subject_id,)).fetchone()
        if not event:
            raise KeyError(subject_id)

        query = f'"{event["series_title"]}" {event["event_type"]} {event["number"] or ""}'.strip()
        provider_id, result = await self.router.execute(
            "web_search", {"query": query, "count": min(10, self.max_sources * 2), "job_id": f"research:{subject_id}"}, commercial_only=True
        )

        candidates = []
        seen_urls = set()
        for item in (result.output or []):
            url = item.get("url")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            candidates.append(item)
            if len(candidates) >= self.max_sources * 2:
                break

        stored = []
        fetched = await self.fetcher.fetch_many([x["url"] for x in candidates[: self.max_sources]])
        for item, page in zip(candidates[: self.max_sources], fetched):
            if isinstance(page, dict) and page.get("error"):
                text = "\n".join(x for x in [item.get("title"), item.get("description")] if x)
                metadata = {"provider_id": provider_id, "source_role": "search_snippet", "fetch_error": page["error"], "quality": self._quality(item["url"])}
                sid = self.collector.store("web_search_snippet", item["url"], item.get("title"), text, metadata)
            else:
                metadata = {"provider_id": provider_id, "source_role": "fetched_page", "quality": self._quality(page.url), "status_code": page.status_code, "content_type": page.content_type, **page.metadata}
                # Keep the search description as metadata, but use fetched page text as evidence.
                if item.get("description"):
                    metadata["search_description"] = item["description"]
                sid = self.collector.store("web_page", page.url, page.title or item.get("title"), page.text, metadata)
            with connect() as conn:
                conn.execute("INSERT OR IGNORE INTO release_event_sources(release_event_id,source_id) VALUES (?,?)", (subject_id,sid))
            stored.append(sid)

        with connect() as conn:
            rows = conn.execute("""SELECT s.*, s.metadata_json FROM sources s
                JOIN release_event_sources r ON r.source_id=s.id WHERE r.release_event_id=?""", (subject_id,)).fetchall()
            source_dicts = []
            for row in rows:
                d = dict(row)
                d["metadata_json"] = json.loads(d.get("metadata_json") or "{}")
                source_dicts.append(d)

        facts = await self.fact_extractor.extract(event, source_dicts)
        fact_ids = self.fact_extractor.persist(facts)

        return {"release_event_id":subject_id,"provider_id":provider_id,"source_ids":stored,"fact_ids":fact_ids,"facts_extracted":len(fact_ids),"query":query}
