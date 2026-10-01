from app.providers.base import ProviderAdapter


class ImageAdapter(ProviderAdapter):
    async def generate(self, prompt, output_path, **kwargs):
        return await self.execute(
            "image_generation",
            {"prompt": prompt, "output_path": str(output_path), **kwargs},
        )
