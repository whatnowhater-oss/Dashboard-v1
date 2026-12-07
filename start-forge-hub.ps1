# start-forge-hub.ps1 — Forge Command Local Windows 11 Launcher (RTX 5070 Ti 16GB)
# Run from anywhere: the script switches into its own backend\ folder first.
$ErrorActionPreference = "Stop"
Write-Host '=== Starting Forge Command Local $0/Day Stack ===' -ForegroundColor Cyan

# Cap Ollama resident models to 1 by default so 14B weights never spill into DDR5 RAM
$env:OLLAMA_MAX_LOADED_MODELS = "1"
$env:OLLAMA_KEEP_ALIVE = "5m"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3 is required on PATH."
}

$BackendDir = Join-Path $PSScriptRoot "backend"
Set-Location $BackendDir

Write-Host "Checking backend dependencies (backend\requirements.txt)..." -ForegroundColor Yellow
python -m pip install --quiet -r requirements.txt

Write-Host "Launching Forge Local Backend at http://127.0.0.1:8765 ..." -ForegroundColor Green
# Open the browser a few seconds after the server starts instead of before it is listening.
Start-Job { Start-Sleep -Seconds 3; Start-Process "http://127.0.0.1:8765" } | Out-Null
python .\forge_local_backend.py
