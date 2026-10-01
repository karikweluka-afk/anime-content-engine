from pathlib import Path
import wave,struct
from app.providers.base import ProviderAdapter,ProviderResult
class MockMusic(ProviderAdapter):
    def __init__(self,provider_id="mock-music"): self.provider_id=provider_id
    async def execute(self,capability,payload):
        if capability!="music_generation": raise ValueError(capability)
        path=Path(payload["output_path"]); path.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(path),"wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100); w.writeframes(struct.pack('<hh',0,0)*44100)
        return ProviderResult(output={"path":str(path)},usage=1)
