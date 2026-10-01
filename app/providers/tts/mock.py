from pathlib import Path
import wave, struct
from app.providers.base import ProviderAdapter, ProviderResult
class MockTTS(ProviderAdapter):
    def __init__(self,provider_id="mock-tts"): self.provider_id=provider_id
    async def execute(self,capability,payload):
        if capability!="speech_synthesis": raise ValueError(capability)
        path=Path(payload["output_path"]); path.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(path),"wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            seconds=max(0.1,float(payload.get("duration_seconds",0.25)))
            w.writeframes(struct.pack("<h",0)*int(16000*seconds))
        return ProviderResult(output={"path":str(path)},usage=1)
