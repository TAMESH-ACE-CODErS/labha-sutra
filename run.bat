@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if exist "%VENV_PY%" goto :venv_ok
echo Creating virtual environment...
python -m venv "%~dp0.venv"
if errorlevel 1 goto :venv_fail

:venv_ok
"%VENV_PY%" -c "import uvicorn" >nul 2>&1
if not errorlevel 1 goto :deps_ok
echo Installing Python dependencies - first run only...
"%VENV_PY%" -m pip install --upgrade pip >nul
"%VENV_PY%" -m pip install -r "%~dp0apps\api\requirements.txt"
if errorlevel 1 goto :deps_fail
:deps_ok

if exist "%~dp0.env" goto :env_ok
if not exist "%~dp0.env.example" goto :env_ok
copy "%~dp0.env.example" "%~dp0.env" >nul
echo Created .env from .env.example
:env_ok

echo.
echo === Labha Sutra startup ===
where docker >nul 2>&1
if errorlevel 1 goto :docker_missing
docker info >nul 2>&1
if errorlevel 1 goto :docker_down

echo Docker detected. Starting WAHA gateway...
docker compose up -d waha >nul 2>&1
if errorlevel 1 docker-compose up -d waha >nul 2>&1
"%VENV_PY%" -c "import time,urllib.request,sys;exec('ok=False\nfor _ in range(20):\n try:\n  urllib.request.urlopen(\x22http://127.0.0.1:3000/api/sessions\x22,timeout=2).close(); ok=True; break\n except Exception:\n  time.sleep(1)\nprint(\x22WAHA is ready on http://127.0.0.1:3000\x22 if ok else \x22WAHA did not respond yet - Labha Sutra will still start; check Docker/WAHA.\x22)')" 2>nul
goto :banner

:docker_missing
echo WARNING: Docker/WAHA not running - starting in MOCK mode
goto :banner

:docker_down
echo WARNING: Docker/WAHA not running - starting in MOCK mode
goto :banner

:banner
echo.
echo Dashboard Frontend:  http://127.0.0.1:8000/dashboard
echo API Docs:            http://127.0.0.1:8000/docs
echo Health Check:        http://127.0.0.1:8000/health
echo WAHA Gateway:        http://127.0.0.1:3000
echo.
echo Starting backend server...
echo Press Ctrl+C to stop.
echo.
"%VENV_PY%" -m uvicorn app.main:app --app-dir "%~dp0apps\api" --host 127.0.0.1 --port 8000 --reload
goto :eof

:venv_fail
echo ERROR: Could not create virtual environment. Ensure Python 3.11+ is installed.
exit /b 1

:deps_fail
echo ERROR: Dependency install failed. Check internet/Python and retry.
exit /b 1
