#!/usr/bin/env python3
"""Launch a controller-connected worker for explicitly configured handlers.

This does not expose arbitrary shell execution. Handlers must be registered by
code, which keeps the worker protocol from becoming a remote command endpoint.
"""
import asyncio
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.infrastructure.remote_worker import RemoteWorkerAgent

async def main():
    url = os.environ["ACE_CONTROLLER_URL"]
    key = os.environ["ACE_API_KEY"]
    classes = tuple(x.strip() for x in os.getenv("COMPUTE_CLASSES", "light").split(",") if x.strip())
    agent = RemoteWorkerAgent(url, key, compute_classes=classes)
    module_name = os.getenv("ACE_REMOTE_HANDLER_MODULE")
    if not module_name:
        raise SystemExit("Set ACE_REMOTE_HANDLER_MODULE to a trusted module exposing register(agent).")
    import importlib
    module = importlib.import_module(module_name)
    register = getattr(module, "register", None)
    if not callable(register):
        raise SystemExit("Remote handler module must expose register(agent).")
    register(agent)
    await agent.run()

if __name__ == "__main__":
    asyncio.run(main())
