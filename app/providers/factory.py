import os
import json
from app.providers.llm.gemini import GeminiAdapter
from app.providers.llm.openai_compatible import OpenAICompatibleAdapter
from app.providers.search.brave import BraveSearchAdapter
from app.providers.tts.elevenlabs import ElevenLabsAdapter
from app.providers.tts.playht import PlayHTAdapter
from app.providers.tts.espeak import EspeakTTSAdapter
from app.providers.music.ace_step import ACEStepAdapter
from app.providers.music.eleven_music import ElevenMusicAdapter
from app.providers.music.http_music import HTTPMusicAdapter
from app.providers.music.procedural import ProceduralMusicAdapter
from app.providers.image.http_image import HTTPImageAdapter
from app.providers.image.procedural import ProceduralImageAdapter


def build_adapter(provider):
    metadata = provider.get("metadata_json") or "{}"
    meta = json.loads(metadata) if isinstance(metadata, str) else metadata
    adapter = provider["adapter"]; pid = provider["id"]
    if adapter == "gemini":
        return GeminiAdapter(pid, meta.get("api_key_env", "GEMINI_API_KEY"), meta.get("model", "gemini-3.6-flash"))
    if adapter in {"groq", "openrouter", "ollama"}:
        return OpenAICompatibleAdapter(pid, meta["base_url"], meta["api_key_env"], meta["model"])
    if adapter == "brave_search":
        return BraveSearchAdapter(pid, meta.get("api_key_env", "BRAVE_SEARCH_API_KEY"))
    if adapter == "elevenlabs":
        return ElevenLabsAdapter(pid, meta.get("api_key_env", "ELEVENLABS_API_KEY"), meta.get("model", "eleven_multilingual_v2"))
    if adapter == "playht":
        return PlayHTAdapter(pid, meta.get("api_key_env", "PLAYHT_API_KEY"), meta.get("user_id_env", "PLAYHT_USER_ID"))
    if adapter == "espeak":
        return EspeakTTSAdapter(pid)
    if adapter == "ace_step":
        return ACEStepAdapter(
            pid,
            os.getenv("ACESTEP_BASE_URL") or meta.get("base_url"),
            meta.get("api_key_env", "ACESTEP_API_KEY"),
            timeout=int(meta.get("request_timeout_seconds", 120)),
            model=meta.get("model", "acestep-v15-turbo"),
            thinking=meta.get("thinking", False),
            use_format=meta.get("use_format", False),
            vocal_language=meta.get("vocal_language", "en"),
        )
    if adapter == "eleven_music":
        return ElevenMusicAdapter(pid, meta.get("api_key_env", "ELEVENLABS_API_KEY"), meta.get("model", "music_v2_5"))
    if adapter == "http_music":
        return HTTPMusicAdapter(pid, meta["base_url"], meta.get("api_key_env"), meta.get("generate_path", "/generate"), meta.get("poll_path", "/result"))
    if adapter == "procedural_music":
        return ProceduralMusicAdapter(pid)
    if adapter == "http_image":
        return HTTPImageAdapter(pid, meta["base_url"], meta.get("path", "/generate"), meta.get("api_key_env"), default_model=meta.get("model"))
    if adapter == "procedural_image":
        return ProceduralImageAdapter(pid)
    raise ValueError(f"Unknown provider adapter: {adapter}")
