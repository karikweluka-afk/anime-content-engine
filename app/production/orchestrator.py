from pathlib import Path
from app.providers.router import ResourceRouter
from app.production.assets import AssetStore
from app.production.captions import make_caption_segments

class ProductionOrchestrator:
    def __init__(self,router=None,assets=None,work_dir="data/production"):
        self.router=router or ResourceRouter(); self.assets=assets or AssetStore(); self.work_dir=Path(work_dir).resolve()
    def _safe_content_dir(self,content_id):
        cid=str(content_id)
        if not cid or cid in {'.','..'} or Path(cid).name!=cid or any(c in cid for c in '/\\'):
            raise ValueError("Invalid content_id")
        path=(self.work_dir/cid).resolve()
        if self.work_dir not in path.parents: raise ValueError("content_id escapes work directory")
        path.mkdir(parents=True,exist_ok=True); return path
    async def synthesize_script(self,content_id,narration,voice="default",duration_seconds=None):
        output=self._safe_content_dir(content_id)/"narration.wav"
        provider_id,result=await self.router.execute("speech_synthesis",{"text":narration,"voice":voice,"output_path":str(output),"content_id":str(content_id),"duration_seconds":max(0.1, float(duration_seconds if duration_seconds is not None else len(str(narration).split())/2.5))},commercial_only=True)
        local_audio = provider_id == "espeak-local"
        asset_id=self.assets.register(
            "audio", output,
            license_status="commercial_ok" if local_audio else "requires_review",
            metadata={
                "provider_id": provider_id, "content_id": str(content_id),
                "rights_cleared": local_audio,
                "rights_basis": "original_local_offline_tts" if local_audio else "provider_terms_review_required",
                "third_party_content": not local_audio,
                "ai_generated": not local_audio,
                "generation_method": "offline_formant_tts" if local_audio else "hosted_neural_tts",
                "synthetic_voice": True, "ai_realistic": False,
            },
        )
        return {"asset_id":asset_id,"provider_id":provider_id,"path":str(output),"captions":make_caption_segments(narration)}
