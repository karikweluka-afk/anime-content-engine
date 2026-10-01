from app.providers.base import ProviderAdapter, ProviderResult, ProviderError


class MockProvider(ProviderAdapter):
    def __init__(self, provider_id, outputs=None, fail=False):
        self.provider_id = provider_id
        self.outputs = outputs or {}
        self.fail = fail
        self.calls = 0

    async def execute(self, capability, payload):
        self.calls += 1
        if self.fail:
            raise ProviderError("simulated exhaustion", retryable=True)
        return ProviderResult(
            output=self.outputs.get(capability, {"ok": True, "payload": payload}),
            usage=1,
        )
