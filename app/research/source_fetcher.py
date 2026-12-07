import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx


@dataclass
class FetchedSource:
    url: str
    title: str
    text: str
    status_code: int
    content_type: str
    metadata: dict


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "canvas", "template"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.title = ""
        self.description = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            data = {k.lower(): v for k, v in attrs}
            if data.get("name", "").lower() == "description":
                self.description = data.get("content", "") or ""

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self.title += (" " if self.title else "") + text
        self.parts.append(text)

    def text(self):
        return " ".join(self.parts)


def _is_literal_private(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast

def _is_public_host(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain", "::1"} or host.endswith(".local"):
        return False
    try:
        addresses = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # DNS failure is handled by the HTTP request.
    for item in addresses:
        addr = item[4][0]
        try:
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        except ValueError:
            continue
    return True


class SourceFetcher:
    """Fetch public HTTP(S) sources and extract readable text.

    The fetcher deliberately blocks local/private destinations to avoid turning
    search results into an SSRF primitive. It stores bounded text, not raw HTML.
    """

    def __init__(self, timeout=20, max_chars=24000, user_agent="AnimeContentEngine/0.6 research-bot", transport=None, max_redirects=3):
        self.timeout = timeout
        self.max_chars = max_chars
        self.user_agent = user_agent
        self.transport = transport
        self.max_redirects = max(0, int(max_redirects))

    async def fetch(self, url: str) -> FetchedSource:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("unsupported source URL")
        if parsed.username or parsed.password:
            raise ValueError("source URLs must not contain embedded credentials")
        if _is_literal_private(parsed.hostname) or (self.transport is None and not _is_public_host(parsed.hostname)):
            raise ValueError("private/local or unresolved source URL blocked")

        headers = {"User-Agent": self.user_agent, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"}
        current_url = url
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False, headers=headers, transport=self.transport) as client:
            for _ in range(self.max_redirects + 1):
                parsed = urlparse(current_url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or _is_literal_private(parsed.hostname) or (self.transport is None and not _is_public_host(parsed.hostname)):
                    raise ValueError("redirect to private/local or credentialed source blocked")
                response = await client.get(current_url)
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("redirect missing location")
                    from urllib.parse import urljoin
                    current_url = urljoin(current_url, location)
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                body = response.text
                final_url = str(response.url)
                break
            else:
                raise ValueError("too many redirects")

        if "text/html" in content_type or "application/xhtml" in content_type:
            parser = _TextParser()
            parser.feed(body)
            title = parser.title.strip() or parsed.netloc
            text = re.sub(r"\s+", " ", parser.text()).strip()
            description = parser.description.strip()
        else:
            title = parsed.netloc
            text = re.sub(r"\s+", " ", body).strip()
            description = ""

        return FetchedSource(
            url=final_url,
            title=title[:500],
            text=text[: self.max_chars],
            status_code=response.status_code,
            content_type=content_type,
            metadata={"description": description[:2000], "final_url": final_url},
        )

    async def fetch_many(self, urls, concurrency=4):
        sem = asyncio.Semaphore(concurrency)

        async def one(url):
            async with sem:
                try:
                    return await self.fetch(url)
                except Exception as exc:
                    return {"url": url, "error": str(exc)}

        return await asyncio.gather(*(one(url) for url in urls))
