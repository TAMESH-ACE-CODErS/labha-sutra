#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip >/dev/null
pip install -r apps/api/requirements.txt
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi
cd apps/api
echo "Starting Labha Sutra on http://127.0.0.1:8000"
( python -c "import webbrowser,time; time.sleep(1.5); webbrowser.open('http://127.0.0.1:8000')" >/dev/null 2>&1 & )
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
