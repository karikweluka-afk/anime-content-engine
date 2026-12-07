import json
from urllib.parse import urlparse

from app.database.database import connect
from app.research.collector import ResearchCollector
from app.research.fact_extractor import FactExtractor
from app.research.source_fetcher import SourceFetcher
from app.providers.base import ProviderError
from app.providers.router import ResourceRouter


class ResearchEngine:
    """Build an evidence package from monitored sources and optional web search.

    Monitored official URLs are fetched first. A paid search API is optional;
    the release monitor's source links remain usable when no search provider is
    enabled. Search snippets are discovery evidence only and are never treated
    as full source material.
    """

    def __init__(self, router: ResourceRouter, collector=None, fetcher=None, fact_extractor=None, max_sources=6, min_facts=3):
        self.router = router
        self.collector = collector or ResearchCollector()
        self.fetcher = fetcher or SourceFetcher()
        self.fact_extractor = fact_extractor or FactExtractor(router)
        self.max_sources = max(1, int(max_sources))
        self.min_facts = max(1, int(min_facts))

    @staticmethod
    def _quality(url: str) -> str:
        host = (urlparse(url).hostname or "").lower()
        official_markers = (
            "viz.com", "mangaplus.shueisha.co.jp", "shonenjumpplus.com",
            "crunchyroll.com", "shonenjump.com", "kodansha.us",
            "kodansha.co.jp", "shueisha.co.jp",
        )
        if any(host == domain or host.endswith("." + domain) for domain in official_markers):
            return "official"
        if "anilist.co" in host:
            return "metadata"
        return "secondary"

    async def research(self, subject_id: str):
        with connect() as conn:
            event = conn.execute("SELECT * FROM release_events WHERE id=?", (subject_id,)).fetchone()
            linked_rows = conn.execute(
                """SELECT s.* FROM sources s
                   JOIN release_event_sources r ON r.source_id=s.id
                   WHERE r.release_event_id=?""",
                (subject_id,),
            ).fetchall()
        if not event:
            raise KeyError(subject_id)

        query = f'"{event["series_title"]}" {event["event_type"]} {event["number"] or ""}'.strip()
        candidates = []
        seen_urls = set()

        # Re-fetch monitored URLs directly, prioritizing official release sources.
        linked = []
        for row in linked_rows:
            metadata = json.loads(row["metadata_json"] or "{}")
            url = row["url"]
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            linked.append({
                "url": url,
                "title": row["title"],
                "description": metadata.get("description", ""),
                "source_id": row["id"],
                "source_type": row["source_type"],
                "metadata": metadata,
            })
        linked.sort(
            key=lambda item: 0 if str(item["metadata"].get("source_role", "")).startswith("official_") else 1
        )
        candidates.extend(linked)

        search_provider_id = None
        search_error = None
        registry = getattr(self.router, "registry", None)
        search_available = registry is None or bool(registry.available("web_search", commercial_only=True))
        if search_available:
            try:
                search_provider_id, result = await self.router.execute(
                    "web_search",
                    {"query": query, "count": min(10, self.max_sources * 2), "job_id": f"research:{subject_id}"},
                    commercial_only=True,
                )
                for item in (result.output or []):
                    url = item.get("url")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    candidates.append({
                        "url": url,
                        "title": item.get("title"),
                        "description": item.get("description"),
                        "source_id": None,
                        "source_type": "web_page",
                        "metadata": {},
                    })
                    if len(candidates) >= self.max_sources * 2:
                        break
            except ProviderError as exc:
                search_error = str(exc)
        else:
            search_error = "No approved web-search provider is enabled; using monitored source URLs only."

        candidates = candidates[: self.max_sources]
        fetched = await self.fetcher.fetch_many([item["url"] for item in candidates])
        stored = []
        for item, page in zip(candidates, fetched):
            if isinstance(page, dict) and page.get("error"):
                if item.get("source_id"):
                    stored.append(item["source_id"])
                    continue
                text = "\n".join(x for x in [item.get("title"), item.get("description")] if x)
                metadata = {
                    "provider_id": search_provider_id,
                    "source_role": "search_snippet",
                    "fetch_error": page["error"],
                    "quality": self._quality(item["url"]),
                }
                source_id = self.collector.store(
                    "web_search_snippet", item["url"], item.get("title"), text, metadata
                )
            else:
                existing_metadata = item.get("metadata") or {}
                is_monitored = bool(item.get("source_id"))
                metadata = {
                    **existing_metadata,
                    "provider_id": existing_metadata.get("provider") or search_provider_id,
                    "source_role": (
                        "official_fetched_page"
                        if is_monitored and str(existing_metadata.get("source_role", "")).startswith("official_")
                        else "fetched_page"
                    ),
                    "quality": self._quality(page.url),
                    "status_code": page.status_code,
                    "content_type": page.content_type,
                    **page.metadata,
                }
                if item.get("description"):
                    metadata["search_description"] = item["description"]
                source_id = self.collector.store(
                    item.get("source_type") or "web_page",
                    page.url,
                    page.title or item.get("title"),
                    page.text,
                    metadata,
                )
            with connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO release_event_sources(release_event_id,source_id) VALUES (?,?)",
                    (subject_id, source_id),
                )
            stored.append(source_id)

        with connect() as conn:
            rows = conn.execute(
                """SELECT s.* FROM sources s
                   JOIN release_event_sources r ON r.source_id=s.id
                   WHERE r.release_event_id=?""",
                (subject_id,),
            ).fetchall()
            source_dicts = []
            for row in rows:
                item = dict(row)
                item["metadata_json"] = json.loads(item.get("metadata_json") or "{}")
                source_dicts.append(item)

        facts = await self.fact_extractor.extract(event, source_dicts)
        fact_ids = self.fact_extractor.persist(facts)
        status = "complete" if len(fact_ids) >= self.min_facts else "insufficient_evidence"
        return {
            "release_event_id": subject_id,
            "provider_id": search_provider_id,
            "source_ids": list(dict.fromkeys(stored)),
            "fact_ids": fact_ids,
            "facts_extracted": len(fact_ids),
            "status": status,
            "search_error": search_error,
            "query": query,
        }
