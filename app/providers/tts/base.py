from app.providers.base import ProviderAdapter


class TTSAdapter(ProviderAdapter):
    """Capability contract: speech_synthesis."""

    async def synthesize(self, text, voice, output_path):
        return await self.execute(
            "speech_synthesis",
            {"text": text, "voice": voice, "output_path": str(output_path)},
        )
