from pathlib import Path
import base64
from app.providers.base import ProviderAdapter,ProviderResult
# 1x1 PNG
_PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
class MockImage(ProviderAdapter):
    def __init__(self,provider_id="mock-image"): self.provider_id=provider_id
    async def execute(self,capability,payload):
        if capability!="image_generation": raise ValueError(capability)
        path=Path(payload["output_path"]); path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(_PNG)
        return ProviderResult(output={"path":str(path)},usage=1)
