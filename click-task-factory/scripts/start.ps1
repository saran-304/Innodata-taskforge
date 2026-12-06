# Start the TaskForge dashboard + API on http://127.0.0.1:8000
#   powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\start.ps1 [-Port 8000]
param([int]$Port = 8000)
$ErrorActionPreference = "Stop"
$Factory = Split-Path -Parent $PSScriptRoot
Set-Location $Factory
$Python = Join-Path $Factory ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Run scripts\setup.ps1 first (.venv not found)" }
$Harbor = Join-Path $Factory ".venv\Scripts\harbor.exe"
if (Test-Path $Harbor) { $env:TASKFORGE_HARBOR = $Harbor }
Write-Host "DEVFACTORY on http://127.0.0.1:$Port  (app: /app, factory: /factory; Ctrl+C to stop)"
& $Python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port $Port
