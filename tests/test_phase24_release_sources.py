import asyncio
import json
from datetime import datetime

from app.database.database import initialize, connect
from app.research.adapters.viz_catalog import VizCatalogAdapter
from app.research.adapters.manga_plus import MangaPlusTitleAdapter


class Resp:
    def __init__(self, text):
        self.text = text
    def raise_for_status(self):
        pass


class Client:
    html = ""
    def __init__(self, *a, **kw): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def get(self, url): return Resp(self.html)


def test_viz_catalog_multi_series(monkeypatch, tmp_path):
    initialize(tmp_path / "db.sqlite")
    import app.research.adapters.viz_catalog as m
    Client.html = """
    <html><body>
      One Piece Latest: Chapter 1193 September 13
      Boruto: Two Blue Vortex Latest: Chapter 37 September 17
      One-Punch Man Latest: Chapter 238 September 24
    </body></html>
    """
    monkeypatch.setattr(m.httpx, "AsyncClient", Client)
    a = VizCatalogAdapter(
        "viz", "https://www.viz.com/shonenjump",
        [
            {"series_id": "one-piece", "series_title": "One Piece"},
            {"series_id": "boruto", "series_title": "Boruto: Two Blue Vortex"},
            {"series_id": "opm", "series_title": "One-Punch Man"},
        ],
    )
    first = asyncio.run(a.poll())
    assert first == []
    second = asyncio.run(a.poll())
    assert second == []
    Client.html = Client.html.replace("Chapter 1193", "Chapter 1194")
    third = asyncio.run(a.poll())
    assert [(e.series_id, e.number) for e in third] == [("one-piece", 1194)]


def test_manga_plus_latest_and_date(monkeypatch, tmp_path):
    initialize(tmp_path / "db.sqlite")
    import app.research.adapters.manga_plus as m
    Client.html = """
    <html><body>
      <h1>One Piece</h1>
      #1191 · Aug 23, 2026 Chapter 1191: There's Still Loki
      #1192 · Sep 6, 2026 Chapter 1192: We Won't Stand For It!!!
      #1194 · Sep 27, 2026 Chapter 1194: All Things Are In Flux
    </body></html>
    """
    monkeypatch.setattr(m.httpx, "AsyncClient", Client)
    a = MangaPlusTitleAdapter("mp", "https://mangaplus.shueisha.co.jp/titles/100020", "manga", "op", "One Piece", emit_initial=True)
    events = asyncio.run(a.poll())
    assert len(events) == 1
    assert events[0].number == 1194
    assert events[0].published_at.year == 2026
    assert events[0].published_at.day == 27
    assert events[0].metadata["source_confidence"] == 1.0


def test_manga_plus_no_duplicate_after_restart(monkeypatch, tmp_path):
    initialize()
    import app.research.adapters.manga_plus as m
    Client.html = "<html><body>#37 · Sep 17, 2026 Chapter 37: Trust</body></html>"
    monkeypatch.setattr(m.httpx, "AsyncClient", Client)
    a1 = MangaPlusTitleAdapter("mp", "https://x", "manga", "boruto", "Boruto: Two Blue Vortex")
    assert asyncio.run(a1.poll()) == []
    a2 = MangaPlusTitleAdapter("mp", "https://x", "manga", "boruto", "Boruto: Two Blue Vortex")
    assert asyncio.run(a2.poll()) == []
    with connect() as c:
        row = c.execute("select state_json from monitor_state where adapter_id='mangaplus:mp'").fetchone()
        assert json.loads(row["state_json"])["last_number"] == 37

def test_runtime_builds_new_monitor_types(monkeypatch):
    from app.runtime.build import build_monitor
    monitor = build_monitor("config/releases.yaml")
    names = [a.name for a in monitor.adapters]
    assert "viz-shonen-jump-catalog" in names
    assert "mangaplus-one-piece" in names
    assert "mangaplus-boruto-two-blue-vortex" in names
