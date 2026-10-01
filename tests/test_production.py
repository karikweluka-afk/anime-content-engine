from pathlib import Path
import asyncio
from app.database.database import initialize
from app.providers.registry import ProviderRegistry
from app.providers.router import ResourceRouter
from app.providers.tts.mock import MockTTS
from app.production.orchestrator import ProductionOrchestrator


def test_tts_production_path(tmp_path, monkeypatch):
    import app.database.database as database
    db = tmp_path / "production.db"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    initialize(db)

    registry = ProviderRegistry()
    registry.register("tts", "tts", "mock", ["speech_synthesis"],
                      license_status="commercial_ok")
    registry.set_capacity("tts", remaining=10, health="healthy")

    router = ResourceRouter(registry)
    router.attach("tts", MockTTS("tts"))

    orch = ProductionOrchestrator(router=router, work_dir=tmp_path / "work")
    result = asyncio.run(
        orch.synthesize_script("content-1", "This is a test narration.")
    )

    assert Path(result["path"]).exists()
    assert result["captions"]
