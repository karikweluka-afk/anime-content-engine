"""Live provider diagnostics for controlled Phase 33 onboarding.

The probe never changes provider configuration or quota state. It is intentionally
small: it validates credentials and a minimal request only when --live is used.
"""
import asyncio
import time
from dataclasses import asdict, dataclass
from pathlib import Path
import os

from app.providers.manager import ProviderManager

@dataclass
class ProbeResult:
    provider_id: str
    kind: str
    status: str
    latency_ms: float | None = None
    detail: str | None = None

async def probe(config_path="config/providers.yaml", live=False):
    manager = ProviderManager(config_path)
    router = manager.load()
    results=[]
    for pid, adapter in router.adapters.items():
        row = manager.registry.get(pid)
        started=time.perf_counter()
        if not live:
            results.append(ProbeResult(pid, row["kind"], "credentialed", detail="adapter loaded"))
            continue
        try:
            kind=row["kind"]
            if kind == "search":
                cap="web_search"; payload={"query":"site:youtube.com YouTube official"}
            elif kind == "tts":
                cap="speech_synthesis"; payload={"text":"Provider health check."}
            elif kind == "music":
                cap="music_generation"; payload={"prompt":"instrumental health check","duration_seconds":1}
            elif kind == "image":
                cap="image_generation"; payload={"prompt":"simple abstract test image"}
            else:
                cap="text_generation"; payload={"prompt":"Reply with exactly: OK","max_tokens":8}
            result=await adapter.execute(cap,payload)
            results.append(ProbeResult(pid, kind, "ok", round((time.perf_counter()-started)*1000,1), detail="live request succeeded"))
        except Exception as exc:
            results.append(ProbeResult(pid, row["kind"], "failed", round((time.perf_counter()-started)*1000,1), detail=str(exc)[:500]))
    return [asdict(x) for x in results]

def run(config_path="config/providers.yaml", live=False):
    return asyncio.run(probe(config_path, live))
