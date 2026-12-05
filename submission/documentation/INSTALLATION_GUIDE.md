# Installation Guide

## Prerequisites

| Tool | Version used for the recorded run | Notes |
|---|---|---|
| Python | 3.11+ (3.13.18 used) | runs the factory; task images use 3.12 |
| Git | any recent | baseline clone, worktrees, `git archive` |
| Docker Engine + Compose v2 | 29.9 / compose 5.7 | daemon must be running |
| Harbor | 0.25.0 | `pip install "harbor==0.25.*"` |

Linux or macOS is recommended. On Windows use WSL2 with Docker Desktop's WSL
integration — the pre-audit notes record permission problems running Harbor from
Git Bash.

## Setup

```bash
git clone https://github.com/saran-304/innodata-taskforge
cd innodata-taskforge/click-task-factory
python -m venv .venv
source .venv/bin/activate        # Windows (PowerShell): .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The first pipeline run clones `https://github.com/pallets/click` into
`click-task-factory/.work/click` and verifies commit
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. To use an existing clone instead:

```bash
export TASKFORGE_CLICK_REPO=/path/to/click
```

The task images need only the pinned base image
`python:3.12-slim@sha256:5b5fe805…`; everything else (Click source, pytest, flit_core)
is inside each package's `environment/` folder. If Docker Hub rate-limits you, add a
registry mirror, for example in `/etc/docker/daemon.json`:

```json
{"registry-mirrors": ["https://mirror.gcr.io"]}
```

## Optional: live LLM discovery

Credentials are read only from environment variables and never written to disk:

```bash
export TASKFORGE_LLM_PROVIDER=anthropic     # or groq
export ANTHROPIC_API_KEY=...                # or GROQ_API_KEY=...
export TASKFORGE_LLM_MODEL=claude-sonnet-5-5   # optional override
```

Without them, discovery uses the stored AI batches and task sources and records
`live_llm: not_configured`.

## Verify the installation

```bash
python -m pytest -q tests_pipeline          # 30 tests, no Docker needed
python -m taskforge analyze                  # clones + verifies the baseline
docker info >/dev/null && harbor --version   # 0.25.0
```

## Start the dashboard

```bash
cd backend
python -m uvicorn app.main:app --port 8000
# open http://localhost:8000
```

The backend finds `harbor` next to the Python interpreter; otherwise set
`TASKFORGE_HARBOR=/path/to/harbor`.
