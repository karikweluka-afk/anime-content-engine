#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
from app.infrastructure.preflight import check_requirements, probe_host, render_benchmark

parser = argparse.ArgumentParser()
parser.add_argument("--benchmark", action="store_true")
args = parser.parse_args()
probe = probe_host()
result = check_requirements(probe)
if args.benchmark:
    result["ffmpeg_benchmark"] = render_benchmark()
print(json.dumps(result, indent=2))
raise SystemExit(0 if result["ok"] else 1)
