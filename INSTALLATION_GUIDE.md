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

Start DEVFACTORY (API, `/app` and the legacy `/factory` dashboard):

```powershell
powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\start.ps1
```

Then open http://127.0.0.1:8000/ (landing page) or http://127.0.0.1:8000/app (sign up there). The database is created and migrated on first start.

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
| `DEVFACTORY_DEMO_MODE` / `DEVFACTORY_DEMO_ALLOW_PRODUCTION` | Local demo mode for judging (see below and SECURITY.md). Off by default. |
| `DEVFACTORY_SANDBOX_*` | Test-sandbox image and limits (see `.env.example`). |
| `DOCKER_SOCKET_GID` | Linux hosts with `docker-compose.sandbox.yml`: group id of `/var/run/docker.sock`. |

## DEVFACTORY first run

The database (SQLite in `click-task-factory/data/` by default) is created and migrated automatically when the server starts. In development a random encryption key is generated in `click-task-factory/data/` if `TASKFORGE_SECRET_KEY` is not set; set it explicitly for any shared or production instance.

Linux / macOS:

```bash
cd click-task-factory
scripts/start.sh                                                         # open http://127.0.0.1:8000/app and sign up
```

Windows PowerShell:

```powershell
cd click-task-factory
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# open http://127.0.0.1:8000/app and sign up
```

Operator commands (both systems; run from `click-task-factory/backend` with the venv's Python):

| Command | Purpose |
|---|---|
| `python -m app.saas.cli migrate` | Apply database migrations (back up the database first) |
| `python -m app.saas.cli create-admin you@example.com` | Create or promote a platform administrator (asks for a password) |
| `python -m app.saas.cli import-factory you@example.com` | Register the built-in Click factory tasks and Harbor runs in the first workspace that user administers (or `--workspace ID`) |
| `python -m app.saas.cli reset-link you@example.com` | Print a password-reset link when SMTP is not configured |
| `python -m app.saas.cli worker` | Run background jobs in a separate process (set `TASKFORGE_INPROCESS_WORKER=0` for the API) |

Optional PostgreSQL: set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/devfactory` in `.env` (the `psycopg` driver is in the requirements). The test suite runs against PostgreSQL when `TASKFORGE_TEST_DATABASE_URL` is set.

GitHub App and AI providers: see [DEPLOYMENT.md §7](DEPLOYMENT.md#7-github-app-private-and-organisation-repositories) and *Settings → AI providers* in the app. All DEVFACTORY settings are listed in [`.env.example`](.env.example).

## Hackathon demo with Docker Compose (Windows, macOS, Linux)

This is the judge path: open the workspace without registering, import a repository, generate tasks, inspect the validation, export. It needs Docker Desktop (or Docker Engine with Compose v2) and, for task generation, a Gemini API key.

1. Create `.env` from `.env.example` (never commit it) and set at least:

   ```text
   TASKFORGE_API_TOKEN=<random string>
   TASKFORGE_SECRET_KEY=<random string, back it up>
   DEVFACTORY_DEMO_MODE=1
   DEVFACTORY_DEMO_ALLOW_PRODUCTION=1
   ```

   Generate the random strings with `python -c "import secrets;print(secrets.token_urlsafe(48))"`. On Linux also set `DOCKER_SOCKET_GID` to the output of `stat -c %g /var/run/docker.sock`. Leave `DEVFACTORY_DEMO_*` out on any machine that others can reach (see SECURITY.md, "Local demo mode").

2. Start the stack **with the sandbox override**, which gives the worker container Docker access so it can run tests (read SECURITY.md, "Docker socket", first):

   ```powershell
   docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build
   ```

   Without the override the application still works, but the Overview shows *Test sandbox: unavailable* and no task can be validated. Volumes and the database are kept across restarts; `docker compose down` (without `-v`) does not delete them.

3. Open http://localhost:8000/ and choose **Open Workspace** (you are signed in as the local demo user) or **Try Sample Repository** (pallets/click pinned at `cf19179e`).

4. *Settings → AI providers*: add your Gemini key and run *Test connection*. The key is stored encrypted on the server and never sent to the browser.

5. *Generate Tasks*: pick the imported repository, then run the steps in order: test environment (the existing suite in the sandbox; no Gemini needed), analyse, discover candidates, select up to 5, generate. Each task is valid only if the server's own runs say so; open it in the *Task Library* to see the checks, the runs and their logs, and download the Harbor package, JSON or Markdown.

**If the Overview shows *Test sandbox: unavailable*:** run `docker compose -f docker-compose.yml -f docker-compose.sandbox.yml exec worker docker info`. A *permission denied* error means the worker's user cannot open the socket: on Linux set `DOCKER_SOCKET_GID` (above); on Docker Desktop check the socket's group with `docker compose ... exec worker ls -ln /var/run/docker.sock` and put that number in `DOCKER_SOCKET_GID`. *Cannot connect* means the override file was not included in the command. The web container never needs Docker access; it shows what the worker last reported (refreshed every 30 s).

The first sandbox run pulls `python:3.12-slim` and installs the repository's test dependencies (network needed for that step only; the tests themselves run without network). pytest comes from the wheels shipped in `click-task-factory/vendor/wheels`.

What was verified in the development container (Linux): the image build with the Docker CLI, `web` healthy, the worker reaching Docker through the override as its non-root user, a real sandbox run of an imported repository's suite started from the worker container, the web container showing the worker's sandbox status, and the demo sign-in refused for proxied or non-localhost requests. Not verified there: Docker Desktop on Windows, and a run against the real Gemini API (no key was available).

## Verify the installation

| Check | Expected |
|---|---|
| `python -m pytest -q tests_pipeline` | all tests pass (see VALIDATION_REPORT.md for the count) |
| `curl http://127.0.0.1:8000/api/health` | `"status": "healthy"`, `"database": "ok"`, `"git_available": true` |
| http://127.0.0.1:8000/ | Product page with *Open Workspace* and *Try Sample Repository*; no pricing or sign-up prompts |
| http://127.0.0.1:8000/app | Sign-in page, or the Overview directly in local demo mode; counts come from your workspace only |
| Overview → Readiness | *Test sandbox* and *Gemini* show the server's real status (with the reason when not ready) |
| Settings → AI providers → *Test connection* | `connected` when a valid key is set; otherwise the provider's error |
| `node tests_frontend/factory_ui.js http://127.0.0.1:8765` against `tests_frontend/ai_engineer_server.py` started with `DEVFACTORY_DEMO_MODE=1` | the judge path in a browser with a simulated Gemini endpoint and real sandbox runs: `0 failures` |
| Legacy dashboard http://127.0.0.1:8000/factory | Harbor version and Docker status come from the server, not from a fixed value |

Deployment to a server is covered in [DEPLOYMENT.md](DEPLOYMENT.md).
