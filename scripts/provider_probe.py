#!/usr/bin/env python3
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.database.database import initialize
from app.providers.probe import run

p=argparse.ArgumentParser(description="Validate configured provider adapters")
p.add_argument("--config", default="config/providers.yaml")
p.add_argument("--live", action="store_true", help="send one minimal live request per credentialed provider")
a=p.parse_args()
initialize()
print(json.dumps(run(a.config, a.live), indent=2))
