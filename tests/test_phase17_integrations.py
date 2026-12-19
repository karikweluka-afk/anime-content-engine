import io
import json
import os
import wave
from pathlib import Path
import pytest

from app.providers.base import ProviderResult
from app.providers.http import HTTPProvider
from app.providers.tts.elevenlabs import ElevenLabsAdapter
from app.providers.tts.playht import PlayHTAdapter
from app.providers.music.ace_step import ACEStepAdapter
from app.youtube.metadata import VideoMetadata
from app.youtube.uploader import YouTubeResumableUploader


class FakeResponse:
    def __init__(self, content=b"", data=None, headers=None, status_code=200):
        self.content = content
        self._data = data
        self.headers = headers or {}
        self.status_code = status_code
    def json(self): return self._data
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.text)
    @property
    def text(self): return json.dumps(self._data) if self._data is not None else self.content.decode(errors="ignore")


class FakeHTTP:
    def __init__(self, responses): self.responses = list(responses); self.calls=[]
    async def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return self.responses.pop(0)


def test_http_provider_accepts_absolute_urls(monkeypatch):
    hp = HTTPProvider("https://example.test/base")
    seen = {}
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def request(self, method, url, **kwargs):
            seen["url"] = url
            return FakeResponse()
    monkeypatch.setattr("app.providers.http.httpx.AsyncClient", lambda **kwargs: Client())
    import asyncio
    asyncio.run(hp.request("GET", "https://other.test/audio"))
    assert seen["url"] == "https://other.test/audio"


@pytest.mark.asyncio
async def test_elevenlabs_pcm_is_wrapped_as_valid_wav(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "x")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "voice")
    adapter = ElevenLabsAdapter("e")
    pcm = b"\x00\x00" * 16000
    adapter.http = FakeHTTP([FakeResponse(content=pcm)])
    out = tmp_path / "voice.wav"
    result = await adapter.execute("speech_synthesis", {"text": "hello", "output_path": str(out)})
    with wave.open(str(out), "rb") as w:
        assert w.getframerate() == 16000
        assert w.getnchannels() == 1
        assert w.getnframes() == 16000
    assert result.usage == 1


@pytest.mark.asyncio
async def test_playht_writes_audio_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYHT_API_KEY", "x")
    monkeypatch.setenv("PLAYHT_USER_ID", "u")
    monkeypatch.setenv("PLAYHT_VOICE", "voice")
    adapter = PlayHTAdapter("p")
    adapter.http = FakeHTTP([FakeResponse(content=b"RIFF-test")])
    out = tmp_path / "voice.wav"
    await adapter.execute("speech_synthesis", {"text": "hello", "output_path": str(out)})
    assert out.read_bytes() == b"RIFF-test"


@pytest.mark.asyncio
async def test_ace_step_async_task_flow(tmp_path, monkeypatch):
    adapter = ACEStepAdapter("ace", base_url="http://ace")
    task_data = {"data": {"task_id": "t1"}}
    result_data = {"data": [{"task_id": "t1", "status": 1, "result": json.dumps([{"file": "/v1/audio?path=x.mp3"}])}]}
    adapter.http = FakeHTTP([
        FakeResponse(data=task_data),
        FakeResponse(data=result_data),
    # Keep the mocked payload above the adapter's minimum audio-size guard.
        FakeResponse(content=b"MP3DATA" + (b"x" * 2048)),
    ])
    out = tmp_path / "song.mp3"
    result = await adapter.execute("music_generation", {"prompt": "dark trap", "output_path": str(out), "poll_seconds": 0})
    assert out.read_bytes() == b"MP3DATA" + (b"x" * 2048)
    assert result.metadata["task_id"] == "t1"


@pytest.mark.asyncio
async def test_youtube_uploader_uses_resumable_chunks(tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x" * (600 * 1024))

    class OAuth:
        async def access_token(self): return "token"

    uploader = YouTubeResumableUploader(oauth=OAuth(), chunk_size=256 * 1024)
    import app.youtube.uploader as mod
    seen = []

    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs):
            seen.append(("post", kwargs)); return FakeResponse(headers={"location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"})
        async def put(self, url, **kwargs):
            seen.append(("put", kwargs["headers"]))
            if kwargs["headers"]["Content-Range"].startswith("bytes 0-"):
                return FakeResponse(status_code=308, headers={"range": "bytes=0-262143"})
            return FakeResponse(status_code=201, data={"id": "abc123"})

    old = mod.httpx.AsyncClient
    mod.httpx.AsyncClient = lambda **kwargs: Client()
    try:
        result = await uploader.publish(video, VideoMetadata("T", "D", ["a"], privacy_status="private"))
    finally:
        mod.httpx.AsyncClient = old
    assert result.external_id == "abc123"
    assert sum(1 for x, _ in seen if x == "put") == 2

@pytest.mark.asyncio
async def test_durable_workflow_chains_release_to_publish(tmp_path, monkeypatch):
    from app.research.models import ReleaseEvent
    from app.research.release_store import ReleaseStore
    from app.workflow.handlers import Workflow
    from app.queue.queue import JobQueue
    from app.providers.tts.mock import MockTTS
    from app.providers.image.mock import MockImage
    from datetime import datetime, timezone

    class Router:
        def __init__(self):
            self.tts = MockTTS(); self.image = MockImage()
        async def execute(self, capability, payload, **kwargs):
            if capability == "web_search":
                return "search", ProviderResult([{"title":"Official chapter report","url":"https://example.test/ch1","description":"The chapter confirms the new event."}], usage=1)
            if capability == "fact_check":
                source_payload = json.loads(payload["prompt"].split("Sources:", 1)[1].strip())
                source_id = next(item["id"] for item in source_payload if item["text"])
                facts = [
                    {"subject":"The chapter","predicate":"escalates","object":"the conflict after a new clue","confidence":0.95,"source_ids":[source_id],"quote":"The conflict escalates after the new clue."},
                    {"subject":"The chapter","predicate":"introduces","object":"a new clue","confidence":0.94,"source_ids":[source_id],"quote":"A new clue changes the conflict."},
                    {"subject":"The chapter","predicate":"ends with","object":"a final reveal","confidence":0.93,"source_ids":[source_id],"quote":"The final reveal changes what comes next."},
                ]
                return "llm", ProviderResult(json.dumps(facts), usage=1)
            if capability == "text_generation":
                text = ("The latest chapter changes everything. The heroes discover a major clue, and the conflict escalates immediately. "
                        "The first major development reveals why the characters were forced into this confrontation, while the second changes the balance of power. "
                        "The chapter then follows the consequences of that decision as the main characters react to the new information and try to understand what it means. "
                        "The most important moment comes near the end, when a final reveal connects the earlier clues and changes what the audience should expect next. "
                        "The ending raises the stakes for the next chapter and gives the story a clear new direction. "
                        "This recap sticks to the researched evidence, avoids invented dialogue, and focuses on the events that matter most for viewers who want the complete chapter story quickly.")
                return "llm", ProviderResult(text, usage=1)
            if capability == "speech_synthesis":
                r = await self.tts.execute(capability, payload); return "tts", r
            if capability == "image_generation":
                r = await self.image.execute(capability, payload); return "image", r
            raise AssertionError(capability)

    class Publisher:
        async def publish(self, video_path, metadata):
            assert Path(video_path).exists()
            from app.youtube.publisher import PublishResult
            return PublishResult("vid123", "published", "https://youtube.test/vid123", {"title": metadata.title})

    event = ReleaseEvent("test", "1", "manga", "op", "One Piece", "chapter", 1200,
                         "Chapter 1200", "https://example.test/ch1", datetime.now(timezone.utc))
    ReleaseStore().insert(event)
    router = Router()

    import app.research.researcher as researcher_module
    from app.research.source_fetcher import FetchedSource

    class FakeFetcher:
        async def fetch_many(self, urls, concurrency=4):
            text = (
                "The conflict escalates after the new clue. "
                "A new clue changes the conflict. "
                "The final reveal changes what comes next."
            )
            return [
                FetchedSource(url=url, title="Official chapter report", text=text,
                              status_code=200, content_type="text/html", metadata={})
                for url in urls
            ]

    monkeypatch.setattr(researcher_module, "SourceFetcher", lambda: FakeFetcher())
    workflow = Workflow(router, Publisher(), work_dir=str(tmp_path / "production"))
    ids = await workflow.plan_content({"payload": {"limit": 10}})
    assert len(ids) == 1
    q = JobQueue()
    handlers = {
        "research_release": workflow.research_release,
        "generate_script": workflow.generate_script,
        "produce_short": workflow.produce_short,
        "publish_youtube": workflow.publish_youtube,
    }
    for _ in range(10):
        # The controller's local worker is restricted to light jobs. Heavy
        # rendering is claimed only by a registered remote compute node.
        job = q.claim(300, compute_classes=("light",))
        if not job:
            break
        await handlers[job["type"]](job)
        q.complete(job["id"])

    from app.database.database import connect
    with connect() as conn:
        item = conn.execute(
            "SELECT status FROM content_items WHERE id=?", (ids[0],)
        ).fetchone()
        render = conn.execute(
            "SELECT status,compute_class FROM jobs WHERE type='render_short' "
            "AND json_extract(payload_json,'$.content_id')=? ORDER BY created_at DESC LIMIT 1",
            (ids[0],),
        ).fetchone()
        publication = conn.execute(
            "SELECT 1 FROM jobs WHERE type='publish_youtube' "
            "AND json_extract(payload_json,'$.content_id')=?", (ids[0],)
        ).fetchone()
    assert item["status"] == "rendering"
    assert render and render["status"] == "pending" and render["compute_class"] == "heavy"
    assert publication is None

    # Human approval endpoints are deliberately not part of the release path.
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        assert client.get("/review/pending").status_code == 404
