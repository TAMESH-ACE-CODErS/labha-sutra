#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi
source .venv/bin/activate
if [ ! -f ".venv/bin/uvicorn" ]; then
  python -m pip install --upgrade pip >/dev/null
  pip install -r apps/api/requirements.txt
fi
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

if command -v docker >/dev/null 2>&1; then
  if docker info >/dev/null 2>&1; then
    echo "Ensuring WAHA (WhatsApp gateway) is running..."
    docker compose up -d waha >/dev/null 2>&1 || docker-compose up -d waha >/dev/null 2>&1 || true
    WAHA_OK=0
    for i in $(seq 1 20); do
      if curl -fsS --max-time 2 http://127.0.0.1:3000/api/sessions >/dev/null 2>&1; then
        WAHA_OK=1
        break
      fi
      sleep 1
    done
    if [ "$WAHA_OK" = "1" ]; then
      echo "WAHA Ready on http://127.0.0.1:3000"
    else
      echo "WAHA did not respond on :3000 yet (Labha Sutra will still start; check Docker/WAHA)."
    fi
  else
    echo "[WARN] Docker is not running. Starting Labha Sutra in MOCK mode. Start Docker and rerun to auto-start WAHA."
  fi
else
  echo "[WARN] Docker not found. Starting Labha Sutra in MOCK mode (WhatsApp needs WAHA/Docker)."
fi

cd apps/api
echo "Starting Labha Sutra (backend + dashboard frontend)..."
echo "Dashboard:  http://127.0.0.1:8000/dashboard"
echo "API docs:   http://127.0.0.1:8000/docs"
echo "Health:     http://127.0.0.1:8000/health"
echo "WAHA:       http://127.0.0.1:3000"
( python -c "import time,urllib.request,webbrowser
for _ in range(45):
    try:
        urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)
        break
    except Exception:
        time.sleep(1)
webbrowser.open('http://127.0.0.1:8000/dashboard')" >/dev/null 2>&1 & )
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
