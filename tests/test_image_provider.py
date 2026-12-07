import asyncio
import base64

from app.providers.image.http_image import HTTPImageAdapter


class FakeResponse:
    headers = {"content-type": "application/json"}

    def json(self):
        return {"data": [{"b64_json": base64.b64encode(b"fake-image-bytes").decode()}]}


class FakeHTTP:
    def __init__(self):
        self.calls = []

    async def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return FakeResponse()


def test_http_image_adapter_supports_openai_image_response(tmp_path, monkeypatch):
    adapter = HTTPImageAdapter(
        "test-image",
        "https://images.example",
        "/v1/images/generations",
        default_model="test/model",
    )
    fake = FakeHTTP()
    monkeypatch.setattr(adapter, "http", fake)

    output = tmp_path / "generated.png"
    result = asyncio.run(adapter.execute(
        "image_generation",
        {"prompt": "original anime-inspired background", "output_path": str(output)},
    ))

    assert output.read_bytes() == b"fake-image-bytes"
    assert result.output == str(output)
    assert fake.calls[0][0:2] == ("POST", "/v1/images/generations")
    assert fake.calls[0][2]["json"]["model"] == "test/model"
