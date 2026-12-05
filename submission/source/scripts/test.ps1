# Run the TaskForge test suites.
#   scripts\test.ps1              # factory unit + API tests (no Docker needed)
#   scripts\test.ps1 -Frontend    # + browser smoke test (needs Node.js + Playwright and a running server)
#   scripts\test.ps1 -Harbor      # + harbor lint/NOP/Oracle for the selected tasks (Docker + Harbor, ~10 min)
param([switch]$Frontend, [switch]$Harbor)
$ErrorActionPreference = "Stop"
$Factory = Split-Path -Parent $PSScriptRoot
Set-Location $Factory
$Python = Join-Path $Factory ".venv\Scripts\python.exe"
& $Python -m pytest -q tests_pipeline
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Frontend) {
    & node tests_frontend\smoke.js http://127.0.0.1:8000
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if ($Harbor) {
    $HarborExe = Join-Path $Factory ".venv\Scripts\harbor.exe"
    if (Test-Path $HarborExe) { $env:TASKFORGE_HARBOR = $HarborExe }
    & $Python -m taskforge validate --run-id ("windows-" + (Get-Date -Format "yyyyMMddTHHmmss"))
    exit $LASTEXITCODE
}
