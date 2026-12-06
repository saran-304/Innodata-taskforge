#!/usr/bin/env bash
# Run the test suites.  Usage: scripts/test.sh [--frontend URL] [--harbor]
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
"$PY" -m pytest -q tests_pipeline
while [ $# -gt 0 ]; do
  case "$1" in
    --frontend) NODE_PATH="${NODE_PATH:-$(npm root -g 2>/dev/null || true)}" node tests_frontend/smoke.js "${2:-http://127.0.0.1:8000}" && NODE_PATH="${NODE_PATH:-$(npm root -g 2>/dev/null || true)}" node tests_frontend/devfactory_smoke.js "${2:-http://127.0.0.1:8000}"; shift ;;
    --harbor) "$PY" -m taskforge validate --run-id "rerun-$(date -u +%Y%m%dT%H%M%SZ)" ;;
  esac
  shift
done
