@echo off
setlocal EnableExtensions
cd /d "%~dp0"

where docker >nul 2>&1
if errorlevel 1 goto :no_docker

echo Stopping WAHA container - sessions and DB are kept...
docker compose stop waha
if errorlevel 1 docker-compose stop waha
echo Done.
goto :eof

:no_docker
echo WARNING: Docker not found; nothing to stop.
