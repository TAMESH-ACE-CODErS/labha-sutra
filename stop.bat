@echo off
setlocal
cd /d %~dp0
where docker >nul 2>nul
if %errorlevel%==0 (
  echo Stopping WAHA container (sessions/DB are kept)...
  docker compose stop waha
  if errorlevel 1 docker-compose stop waha
  echo Done.
) else (
  echo [WARN] Docker not found; nothing to stop.
)
