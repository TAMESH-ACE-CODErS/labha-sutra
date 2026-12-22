@echo off
setlocal
cd /d %~dp0
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv
)
call .venv\Scripts\activate
python -m pip install --upgrade pip >nul
pip install -r apps\api\requirements.txt
if not exist .env (
  copy .env.example .env >nul
  echo Created .env from .env.example
)
cd apps\api
echo Starting Labha Sutra on http://localhost:8000
start "" http://localhost:8000
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
