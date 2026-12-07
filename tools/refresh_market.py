"""Refresh the cached second-hand market prices now (the app also does this nightly at 02:00 IST).

Usage: python tools/refresh_market.py [--types-only] [--pause SECONDS]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reway_agent import app as _app  # noqa: F401  (loads .env)
from reway_agent import refresh
from reway_agent.lookup import get_provider

if __name__ == "__main__":
    pause = float(sys.argv[sys.argv.index("--pause") + 1]) if "--pause" in sys.argv else refresh.PAUSE_S
    res = refresh.run_once(get_provider(), models=0 if "--types-only" in sys.argv else 30, pause_s=pause)
    print(json.dumps(res, indent=1))
