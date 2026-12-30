@echo off
setlocal
cd /d %~dp0
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv
)
call .venv\Scripts\activate
if not exist .venv\Scripts\uvicorn.exe (
  python -m pip install --upgrade pip >nul
  pip install -r apps\api\requirements.txt
)
if not exist .env (
  copy .env.example .env >nul
  echo Created .env from .env.example
)
where docker >nul 2>nul
if %errorlevel%==0 (
  docker info >nul 2>nul
  if %errorlevel%==0 (
    echo Ensuring WAHA (WhatsApp gateway) is running...
    docker compose up -d waha >nul 2>nul
    if errorlevel 1 docker-compose up -d waha >nul 2>nul
    powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 20;$i++){ try { $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:3000/api/sessions; if($r.StatusCode -ge 200){ $ok=$true; break } } catch { Start-Sleep -Seconds 1 } }; if($ok){ Write-Host 'WAHA Ready on http://127.0.0.1:3000' } else { Write-Host 'WAHA did not respond on :3000 yet (Labha Sutra will still start; check Docker/WAHA).' }"
  ) else (
    echo [WARN] Docker Desktop is not running. Starting Labha Sutra in MOCK mode. Start Docker Desktop and rerun to auto-start WAHA.
  )
) else (
  echo [WARN] Docker not found. Starting Labha Sutra in MOCK mode ^(WhatsApp needs WAHA/Docker^).
)
cd apps\api
echo Starting Labha Sutra (backend + dashboard frontend)...
echo Dashboard:  http://127.0.0.1:8000/dashboard
echo API docs:   http://127.0.0.1:8000/docs
echo Health:     http://127.0.0.1:8000/health
echo WAHA:       http://127.0.0.1:3000
start "" powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 45;$i++){ try { $r=Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8000/health; if($r.StatusCode -eq 200){ Start-Process 'http://127.0.0.1:8000/dashboard'; break } } catch { }; Start-Sleep -Seconds 1 }"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
