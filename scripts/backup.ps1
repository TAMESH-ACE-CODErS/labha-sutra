# Labha Sutra backup (DB + uploads -> backups/labha-YYYYMMDD-HHMMSS.zip, keeps last 14)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
& (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $PSScriptRoot "backup.py")
