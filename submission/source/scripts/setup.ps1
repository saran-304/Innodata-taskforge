# TaskForge AI - Windows setup (PowerShell 5.1+ or 7+). Run from any folder:
#   powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\setup.ps1
$ErrorActionPreference = "Stop"
$Factory = Split-Path -Parent $PSScriptRoot
Set-Location $Factory

$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { & py -3 -m venv .venv } else { & python -m venv .venv }
if ($LASTEXITCODE -ne 0) { throw "could not create the virtual environment (install Python 3.11+ from python.org)" }

$Python = Join-Path $Factory ".venv\Scripts\python.exe"
& $Python -m pip install --upgrade pip
& $Python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

$EnvFile = Join-Path (Split-Path -Parent $Factory) ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path (Split-Path -Parent $Factory) ".env.example") $EnvFile
    Write-Host "Created $EnvFile from .env.example - edit it to add keys or a token."
}
& docker version --format "{{.Server.Version}}" 2>$null
if ($LASTEXITCODE -ne 0) { Write-Warning "Docker Desktop is not running: build/validate will be refused until it is." }
& $Python -c "import shutil,sys; sys.exit(0 if shutil.which('harbor') else 1)"
Write-Host "Setup complete. Start the app with scripts\start.ps1"
