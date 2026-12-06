#!/usr/bin/env bash
# Start DEVFACTORY (API, /app, legacy /factory dashboard).  Usage: scripts/start.sh [port]
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-8000}"
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
[ -x .venv/bin/harbor ] && export TASKFORGE_HARBOR="$PWD/.venv/bin/harbor"
echo "DEVFACTORY on http://127.0.0.1:${PORT}  (app: /app, legacy factory dashboard: /factory)"
exec "$PY" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port "$PORT"
