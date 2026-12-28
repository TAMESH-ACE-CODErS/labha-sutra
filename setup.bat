@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python"
  )
)
if not defined PY_CMD (
  echo [ERROR] Python 3.11 or newer was not found on this PC.
  echo Install Python with this exact command, then run setup.bat again:
  echo     winget install Python.Python.3.12
  echo.
  echo Press Enter to exit...
  pause >nul
  exit /b 1
)

%PY_CMD% "%~dp0installer\setup_cli.py" %*
exit /b %ERRORLEVEL%
