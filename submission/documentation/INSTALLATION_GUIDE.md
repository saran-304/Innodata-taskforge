# Installation Guide

> **What has been verified, and where.** I ran every Linux/macOS command below in a Linux cloud container. **The Windows PowerShell commands and scripts have not been run on Windows**: no Windows machine was available, and installing PowerShell in the Linux container was not permitted. They are written for PowerShell 5.1 and 7 and follow the same steps as the verified bash path. Please treat them as unverified until you have run them once.

## Prerequisites

| Tool | Version used in the recorded run | Needed for |
|---|---|---|
| Python | 3.11 or newer (3.13 used; task images use 3.12) | everything |
| Git | any recent | baseline clone, worktrees, `git archive` |
| Docker Engine / Docker Desktop with Compose v2 | 29.9 / Compose 5.7 | build (test classification) and Harbor validation |
| Harbor | 0.25.0 (`harbor==0.25.*`, installed by `requirements.txt`) | validation |
| Node.js and Playwright | optional | browser smoke test only |

You don't need Docker or Harbor to look at the recorded results in the dashboard. Without them, build and validate are refused with a clear message.

## Windows (PowerShell) — not yet verified on Windows

1. Install Python 3.11+ from python.org and tick "Add python.exe to PATH".
2. Install Git for Windows.
3. Install Docker Desktop and start it. WSL 2 backend recommended.
4. Open **PowerShell** and run these commands one at a time.

Get the code:

```powershell
git clone https://github.com/saran-304/Innodata-taskforge.git
cd Innodata-taskforge
git checkout claude/taskforge-web-repair-20261205
```

Create `.venv`, install requirements (including Harbor) and create `.env` from `.env.example`:

```powershell
powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\setup.ps1
```

Start the dashboard and API:

```powershell
powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\start.ps1
```

Then open http://127.0.0.1:8000.

Run the tests, in a second PowerShell window:

| Command | What it runs |
|---|---|
| `powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\test.ps1` | factory unit and API tests |
| `powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\test.ps1 -Harbor` | adds harbor lint, NOP and Oracle for the five tasks (Docker Desktop must be running; about 10 minutes) |

The same steps without the scripts:

```powershell
cd click-task-factory
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q tests_pipeline
$env:TASKFORGE_HARBOR = "$PWD\.venv\Scripts\harbor.exe"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

**Known Windows considerations:**
- **Harbor and Windows:** Harbor drives Linux containers through Docker Desktop. If `harbor run` fails natively, run the same commands inside WSL 2 (Ubuntu) with Docker Desktop's WSL integration enabled. The Linux steps below then apply unchanged. The notes from before the audit record permission problems when running Harbor from Git Bash.
- **Line endings:** `git config core.autocrlf` must not rewrite the `*.sh` files inside the task packages. The repository's `.gitattributes` pins `*.sh` to LF and stores patches byte-exact. If `tests/test.sh` fails in a container with `/bin/bash^M`, re-clone with `git -c core.autocrlf=false clone …`.

## Linux / macOS (verified in a Linux container)

```bash
git clone https://github.com/saran-304/Innodata-taskforge.git
cd Innodata-taskforge/click-task-factory
scripts/setup.sh                 # .venv + requirements + ../.env from .env.example
scripts/test.sh                  # factory unit + API tests
scripts/start.sh                 # http://127.0.0.1:8000
```

Full pipeline and validation:

```bash
.venv/bin/python -m taskforge all        # analyze → discover → build → diversity → validate (~25 min)
.venv/bin/python -m taskforge export     # submission/ + submission.zip + SHA-256 manifest
```

If Docker Hub rate-limits the base-image pull, add a mirror in `/etc/docker/daemon.json`:

```json
{"registry-mirrors": ["https://mirror.gcr.io"]}
```

## Configuration (`.env` at the repository root)

`.env` is git-ignored and never exported. Variables already set in the real environment take precedence over `.env`.

| Variable | Purpose |
|---|---|
| `TASKFORGE_ENV` | `development` (default) or `production`. Production refuses to start without a token. |
| `TASKFORGE_API_TOKEN` | Bearer token for every action endpoint. Without it, actions are accepted only from localhost. |
| `TASKFORGE_PROTECT_READS` | `1` = read endpoints also need the token. |
| `GROQ_API_KEY` / `ANTHROPIC_API_KEY` | Enables live AI discovery. Groq is used automatically when its key is set. |
| `TASKFORGE_LLM_PROVIDER` | `groq`, `anthropic` or `none` (forces stored-batch replay). |
| `TASKFORGE_LLM_MODEL` | Model override; default `openai/gpt-oss-120b` for Groq. |
| `TASKFORGE_HARBOR` | Path to the `harbor` executable, if it is not next to the Python interpreter. |
| `TASKFORGE_CLICK_REPO` | Use an existing Click clone instead of `click-task-factory/.work/click`. |
| `TASKFORGE_PORT` | `docker compose` only: the host port the web container is published on (default 8000). |

## Verify the installation

| Check | Expected |
|---|---|
| `python -m pytest -q tests_pipeline` | all tests pass (see VALIDATION_REPORT.md for the count) |
| `curl http://127.0.0.1:8000/api/health` | `"status": "healthy"` |
| Dashboard → Harbor Validation | Harbor version and Docker status come from the server, not from a fixed value |
| Dashboard → AI Feature Discovery → *Test connection* | `connected` when a valid key is set; otherwise `missing_credentials` or `invalid_credentials` |

Deployment to a server is covered in [DEPLOYMENT.md](DEPLOYMENT.md).
