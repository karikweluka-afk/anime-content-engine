import asyncio
import json

import pytest

from app.providers.base import ProviderError
from app.providers.music.ace_step import ACEStepAdapter


class FakeResponse:
    def __init__(self, data=None, content=b""):
        self._data = data
        self.content = content
        self.headers = {}

    def json(self):
        return self._data


class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if not self.responses:
            raise AssertionError("Unexpected HTTP request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _adapter(tmp_path, responses):
    adapter = ACEStepAdapter(
        "ace-step",
        "https://gpu.example:8001",
        thinking=True,
        vocal_language="en",
    )
    fake = FakeHTTP(responses)
    adapter.http = fake
    output = tmp_path / "song.mp3"
    return adapter, fake, output


def test_ace_step_submits_polls_downloads_and_records_metadata(tmp_path):
    result = [{"file": "/v1/audio?path=%2Ftmp%2Fsong.mp3", "metas": {"bpm": 130}}]
    adapter, fake, output = _adapter(
        tmp_path,
        [
            FakeResponse({"data": {"task_id": "task-123", "status": "queued"}}),
            FakeResponse({"data": [{"task_id": "task-123", "status": 1, "result": json.dumps(result)}]}),
            FakeResponse(content=b"a" * 2048),
        ],
    )

    generated = asyncio.run(
        adapter.execute(
            "music_generation",
            {
                "prompt": "dark cinematic underground trap",
                "lyrics": "[Verse 1]\nOriginal lyrics",
                "duration": 180,
                "output_path": str(output),
            },
        )
    )

    assert output.read_bytes() == b"a" * 2048
    assert generated.output == str(output)
    assert generated.usage == 1
    assert generated.metadata["task_id"] == "task-123"
    assert generated.metadata["result"]["metas"]["bpm"] == 130
    assert [call[0] for call in fake.calls] == ["POST", "POST", "GET"]
    submitted_body = fake.calls[0][2]["json"]
    assert submitted_body["audio_duration"] == 180
    assert submitted_body["thinking"] is True
    assert submitted_body["model"] == "acestep-v15-turbo"
    assert fake.calls[1][2]["json"] == {"task_id_list": ["task-123"]}


def test_ace_step_failed_task_is_not_retried_as_a_new_generation(tmp_path):
    adapter, _, output = _adapter(
        tmp_path,
        [
            FakeResponse({"data": {"task_id": "task-fail"}}),
            FakeResponse({"data": [{"task_id": "task-fail", "status": 2, "error": "out of memory"}]}),
        ],
    )

    with pytest.raises(ProviderError, match="out of memory") as caught:
        asyncio.run(
            adapter.execute(
                "music_generation",
                {"prompt": "test", "duration": 60, "output_path": str(output)},
            )
        )

    assert caught.value.retryable is False
    assert caught.value.consumed is True
    assert not output.exists()


def test_ace_step_timeout_does_not_create_duplicate_gpu_jobs(tmp_path):
    adapter, fake, output = _adapter(
        tmp_path,
        [
            FakeResponse({"data": {"task_id": "task-slow"}}),
            *[FakeResponse({"data": [{"task_id": "task-slow", "status": 0}]}) for _ in range(20)],
        ],
    )

    with pytest.raises(ProviderError, match="timed out") as caught:
        asyncio.run(
            adapter.execute(
                "music_generation",
                {
                    "prompt": "test",
                    "duration": 60,
                    "output_path": str(output),
                    "timeout_seconds": 0.01,
                    "poll_seconds": 0.001,
                },
            )
        )

    assert caught.value.retryable is False
    assert caught.value.consumed is True
    assert fake.calls[0][0] == "POST"
    assert all(call[1] != "/release_task" for call in fake.calls[1:])


def test_ace_step_rejects_audio_download_from_another_host(tmp_path):
    adapter, _, _ = _adapter(tmp_path, [])

    with pytest.raises(ProviderError, match="outside its configured server"):
        adapter._audio_url("https://attacker.example/audio.mp3")


def test_ace_step_rejects_unsupported_duration_before_submitting(tmp_path):
    adapter, fake, output = _adapter(tmp_path, [])

    with pytest.raises(ProviderError, match="between 10 and 600"):
        asyncio.run(
            adapter.execute(
                "music_generation",
                {"prompt": "test", "duration": 601, "output_path": str(output)},
            )
        )

    assert fake.calls == []
