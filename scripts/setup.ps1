# One-time setup: Python venv + packages, frontend packages, local config files.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (-not (Test-Path "backend\.venv")) { py -3.12 -m venv backend\.venv }
& backend\.venv\Scripts\python.exe -m pip install --upgrade pip
& backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
if (-not (Test-Path "config\appsettings.json")) { Copy-Item config\appsettings.example.json config\appsettings.json }
if (-not (Test-Path "frontend\.env.local")) { Copy-Item frontend\.env.example frontend\.env.local }
Push-Location frontend; npm install; Pop-Location
if (-not (Test-Path "samples\labels.json")) { & backend\.venv\Scripts\python.exe samples\generate_samples.py }
Write-Host "Setup done. Edit config\appsettings.json to add an API key (optional), then run scripts\start.ps1"
