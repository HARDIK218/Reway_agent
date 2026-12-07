#!/bin/sh
# Start the Reway quote tool locally: ./run.sh  -> http://localhost:8000
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
[ -f .env ] || cp .env.example .env
exec .venv/bin/uvicorn reway_agent.app:app --host 0.0.0.0 --port 8000
