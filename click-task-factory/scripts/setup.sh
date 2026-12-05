#!/usr/bin/env bash
# TaskForge AI - Linux/macOS setup.  Usage: click-task-factory/scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
[ -f ../.env ] || { cp ../.env.example ../.env; echo "Created ../.env from .env.example"; }
docker version --format '{{.Server.Version}}' >/dev/null 2>&1 || echo "WARNING: Docker is not reachable; build/validate will be refused."
echo "Setup complete. Start with scripts/start.sh"
