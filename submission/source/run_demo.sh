#!/usr/bin/env bash
# End-to-end TaskForge AI demo. Run from click-task-factory/ with the venv active.
# Requires: git, Docker (daemon running), harbor==0.25.* on PATH (or TASKFORGE_HARBOR).
set -euo pipefail
cd "$(dirname "$0")"

echo "== 1. pipeline unit + API tests"
python -m pytest -q tests_pipeline

echo "== 2. repository analysis (verifies baseline cf19179e...)"
python -m taskforge analyze

echo "== 3. feature discovery (AI batches + task sources + optional live LLM)"
python -m taskforge discover

echo "== 4. reference checks, packaging, Docker test classification, quality gate"
python -m taskforge build

echo "== 5. diversity analysis and selection of five tasks"
python -m taskforge diversity

echo "== 6. harbor lint + NOP + Oracle for the selected tasks"
python -m taskforge validate

echo "== 7. export submission/"
python -m taskforge export

python -m taskforge status | head -60
echo
echo "Dashboard: cd backend && python -m uvicorn app.main:app --port 8000  ->  http://localhost:8000"
