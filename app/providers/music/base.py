from app.providers.base import ProviderAdapter


class MusicAdapter(ProviderAdapter):
    async def generate(self, *, prompt, lyrics, duration, output_path, **kwargs):
        return await self.execute(
            "music_generation",
            {
                "prompt": prompt,
                "lyrics": lyrics,
                "duration": duration,
                "output_path": str(output_path),
                **kwargs,
            },
        )
