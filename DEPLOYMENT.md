# Deployment

**Status:** the deployment artefacts exist, and the container was built and checked locally (§5, with the exact output in [VALIDATION_REPORT.md §8](VALIDATION_REPORT.md#8-deployment-check)). **DEVFACTORY has not been deployed to any public host**, because no hosting account or credentials were available in the build session. There is no public URL.

## 1. What has to run where

TaskForge has two very different workloads:

| Workload | Needs | Duration |
|---|---|---|
| **Web tier**: dashboard, API, reading the recorded results | Python 3.11+, a persistent disk for `output/` and `validation/runs/` | requests last milliseconds |
| **Validation worker**: the `build` and `validate` stages | Docker Engine with Compose v2, Harbor 0.25.x, git, network to pull the pinned base image once | 1.5 min per task; about 25 min for the full pipeline |

The worker starts Docker containers, so it needs a Docker daemon and permission to use it, which is root-equivalent on that host.

## 2. Hosting options

| Host | Web tier | Worker | Reason |
|---|---|---|---|
| **Vercel / Netlify functions** | ✗ not suitable | ✗ | Serverless functions have no Docker daemon and no persistent local disk, and their execution time limits are far below a 25-minute pipeline. The backend's background job threads would also be killed after the response returns. A static export of the dashboard alone would show no data, because every view reads the API. |
| **Container platform with a persistent volume** (Render web service plus disk, Fly.io machine plus volume, Railway, Azure Container Apps with Azure Files) | ✓ use the `Dockerfile` | ✗ these platforms give no Docker socket | The web image is self-contained. Mount a volume on `output/` and `validation/runs/`. |
| **A Linux VM** (any cloud) with Docker | ✓ | ✓ | One machine can run both: `docker compose up -d` for the web tier, and the factory installed on the host for the worker (§4). |

**Recommended:** one small Linux VM (2 vCPU, 4 GB RAM, 20 GB disk) running both tiers behind a TLS reverse proxy such as Caddy or nginx. Alternatively, the web tier on a container platform, and the worker on a separate VM that publishes its results to the web tier (§4).

## 3. Web tier

```bash
cp .env.example .env
python -c "import secrets;print(secrets.token_urlsafe(32))"   # put it in TASKFORGE_API_TOKEN
python -c "import secrets;print(secrets.token_urlsafe(48))"   # put it in TASKFORGE_SECRET_KEY (back it up)
docker compose up -d --build                                  # web + worker; TASKFORGE_PORT=8001 in .env for another port
curl -fsS http://127.0.0.1:8000/api/health                    # "database": "ok", "git_available": true
```

Windows PowerShell (Docker Desktop):

```powershell
Copy-Item .env.example .env
python -c "import secrets;print(secrets.token_urlsafe(32))"   # TASKFORGE_API_TOKEN
python -c "import secrets;print(secrets.token_urlsafe(48))"   # TASKFORGE_SECRET_KEY
docker compose up -d --build
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

**Behind a TLS-intercepting proxy** (corporate networks): if `pip install` in the build fails with `CERTIFICATE_VERIFY_FAILED`, pass the proxy's CA as a build secret. It is mounted only during `pip install` and is not stored in the image.

```bash
docker build --secret id=pip_ca,src=/path/to/proxy-ca.crt -t taskforge-web .
```

**Production behaviour** (`TASKFORGE_ENV=production`, which the image sets):
- The app **refuses to start** without `TASKFORGE_API_TOKEN`.
- Every action endpoint requires `Authorization: Bearer <token>`. The dashboard asks for the token in the sidebar and keeps it only in the browser's `localStorage`.
- `TASKFORGE_PROTECT_READS=1` protects the read endpoints too; `/api/health` stays public for load balancers.
- The OpenAPI page is disabled.
- Security headers are set on every response: a CSP, `X-Frame-Options: DENY`, `nosniff` and `no-referrer`.
- No CORS middleware is installed, so only same-origin browser calls work.
- The container runs as an unprivileged user (uid 10001). Compose publishes it on `127.0.0.1` only; put a TLS proxy in front.

**Without Docker or Harbor** (the web image): `build`, `validate` and the full pipeline are refused up front with HTTP 503 and a message saying which tool is missing. Recorded results are never overwritten with environment errors. `analyze`, `discover`, `diversity` and `export` work.

**Health check:** `GET /api/health` returns `{"status":"healthy","version":…,"environment":…,"output_dir_writable":…}`. The Docker `HEALTHCHECK` uses it.

**Persistent storage:**

| Data | Location | Notes |
|---|---|---|
| Pipeline outputs | `output/` (volume `taskforge-output`) | All `*.json`, plus `jobs.json` (job history), `candidate_reviews.json` and `ai_provider_tests.jsonl` |
| Harbor evidence | `validation/runs/` (volume `taskforge-runs`) | |
| Pre-audit evidence | `validation/manpage-*`, `evidence/*` | Shipped read-only in the image |

**Logs:**
- uvicorn writes request and error logs to stdout; collect them with the platform's log driver (`docker compose logs web`).
- Each job's own log is persisted in `output/jobs.json`, capped at 3,000 lines per job and the last 200 jobs.
- A job that was running when the server stopped is marked `interrupted` at the next start and can be retried from the Task Factory page.

**AI keys:**
- Set `GROQ_API_KEY` (or `ANTHROPIC_API_KEY`) in `.env` or the platform's secret store, never in the image.
- The key is read on the server only. `/api/ai/providers` reports whether it is present, never its value.
- `POST /api/ai/providers/groq/test` makes one real request, and the dashboard shows the outcome.

## 4. Validation worker (host install)

On a Linux host with Docker Engine and Compose v2:

```bash
git clone <this repository> && cd innodata-taskforge/click-task-factory
scripts/setup.sh                          # venv + requirements (includes harbor==0.25.*)
# optional: {"registry-mirrors": ["https://mirror.gcr.io"]} in /etc/docker/daemon.json if Docker Hub rate-limits
TASKFORGE_API_TOKEN=<token> scripts/start.sh 8001     # worker API on 127.0.0.1:8001
# or headless:
.venv/bin/python -m taskforge all && .venv/bin/python -m taskforge export
```

**Sharing results with a separate web tier.** Mount the same `output/` and `validation/runs/` volumes (same VM), or copy them over (for example `rsync -a output/ validation/runs/ web-host:/srv/...`). The web tier only reads these files.

**Why the worker is not containerised here.** Harbor drives `docker compose` itself, so a containerised worker needs the host Docker socket and the Compose v2 plugin inside the image. That variant was not built or tested in this session, so it is not offered.

## 5. What was verified, and where

| Check | Result |
|---|---|
| `docker build` and `docker run` with `TASKFORGE_ENV=production` and a token, in the Linux build container | Image built; healthy. Exact output in [VALIDATION_REPORT.md §8](VALIDATION_REPORT.md#8-deployment-check) |
| Starting in production mode without a token | Refused (RuntimeError) |
| Health endpoint, dashboard load and the 401 on an action without a token | Checked against the running container |
| 503 for `build` in the image (no Docker) | Checked; recorded results untouched |
| `docker compose up` and persistence of the job history across container re-creation | Checked (named volume `taskforge-output`) |
| Non-root process, Docker `HEALTHCHECK` | `uid=10001`; `healthy` |
| Public hosting (any provider) | **Not done.** No account or credentials. The remaining action for the owner is in [FINAL_REPORT.md](FINAL_REPORT.md) §Remaining actions |

## 6. DEVFACTORY platform services

`docker compose up -d --build` starts:

| Service | Command | Notes |
|---|---|---|
| `web` | uvicorn (API, `/` landing, `/app`, legacy `/factory`) | Runs the Alembic migrations at start (`TASKFORGE_AUTO_MIGRATE=1`). `TASKFORGE_INPROCESS_WORKER=0`: jobs go to the worker. |
| `worker` | `python -m app.saas.cli worker` | Clones and indexes repositories. Starts only after `web` is healthy (migrations done). Several workers may run; jobs are claimed atomically. |
| `postgres` (profile `postgres`) | PostgreSQL 16 | Optional. Set `POSTGRES_PASSWORD` and `DATABASE_URL=postgresql+psycopg://devfactory:<password>@postgres:5432/devfactory` in `.env`, then `docker compose --profile postgres up -d --build`. |

Runtime data is in the `devfactory-data` volume (`/data`): the SQLite database (when Postgres is not used), the bare repository clones, and the task factory's work (`/data/factory/<session>/tasks/<slug>/`: sources, evidence, Harbor package). In the default stack neither container mounts the Docker socket, so imported repository code is never run and task validation is unavailable (the Overview says so). For local validation add the opt-in override (below).

**Migrations.** They are additive and tested on a populated database (rows preserved, foreign-key check empty, downgrade and upgrade). To run them by hand: `docker compose run --rm web python -m app.saas.cli migrate`. **Back up the database before upgrading.**

**First administrator.** Sign up in the browser (`TASKFORGE_ALLOW_SIGNUP=1`, default), or `docker compose exec web python -m app.saas.cli create-admin you@example.com`. Then set `TASKFORGE_ALLOW_SIGNUP=0` if the instance is private. Without SMTP, `python -m app.saas.cli reset-link <email>` prints a password-reset link.

**AI Engineer (Gemini).** Either save a Gemini key per workspace in Settings → AI providers, or set `GEMINI_API_KEY` in `.env` (server key, used when a workspace has none). Then run the connection test there: the AI Engineer starts only after a real request succeeded. Model choice is limited to `GEMINI_ALLOWED_MODELS`. Migration `0003_ai_engineer` adds two tables (`agent_sessions`, `agent_steps`) and changes nothing else; back up the database first, as for every upgrade.

**Test sandbox (task factory and AI Engineer).** Tests of imported repositories run in Docker containers started by the *worker* (`app/saas/sandbox.py`; files are streamed in and out as tar, so it works from inside a container without bind mounts). The image contains the Docker CLI only. Two ways to give the worker a daemon:

* **Local / judging machine:** `docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build`. The override mounts `/var/run/docker.sock` into the **worker only** and adds the socket's group (`DOCKER_SOCKET_GID`, Linux). That is root-equivalent access to the Docker host: only on a machine you control (SECURITY.md, "Docker socket").
* **Server:** run the worker on a dedicated Docker host (`python -m app.saas.cli worker`, see §4), with `DEVFACTORY_SANDBOX_*` settings as needed.

The standalone worker writes its sandbox status to `<data>/worker-sandbox.json` every 30 s; the web process (which has no Docker) uses it for the Overview and to refuse validation requests while no worker with Docker has reported in the last 2 minutes. Without a sandbox, validation is refused or reported as **not run**, never as passed. Each AI Engineer session's clone is kept under `<data>/agent/<id>/` until the session is closed.

**Local demo mode.** `DEVFACTORY_DEMO_MODE=1` plus `DEVFACTORY_DEMO_ALLOW_PRODUCTION=1` (the stack runs in production mode) lets a visitor on the same machine open `/app` as a demo user. It answers only requests addressed to localhost from a local address without proxy headers. **Never set it on a deployment reachable from other machines**, and never put a reverse proxy in front of an instance that has it on (SECURITY.md, "Local demo mode").

## 7. GitHub App (private and organisation repositories)

Create the App under *GitHub → Settings → Developer settings → GitHub Apps → New GitHub App* (or under an organisation). Replace `https://devfactory.example.com` with `TASKFORGE_PUBLIC_URL`.

| Field | Value |
|---|---|
| Callback URL | `https://devfactory.example.com/api/v1/github/app/callback` |
| Request user authorization (OAuth) during installation | on |
| Setup URL | `https://devfactory.example.com/api/v1/github/app/setup` (redirect on update: on) |
| Webhook URL | `https://devfactory.example.com/api/v1/github/webhook` |
| Webhook secret | a random value, also put in `GITHUB_APP_WEBHOOK_SECRET` |
| Repository permissions — read-only connection | Contents: **Read**, Metadata: Read |
| Repository permissions — development connection | Contents: **Read and write**, Pull requests: **Read and write**, Metadata: Read |
| Never | Administration (DEVFACTORY does not request it) |
| Subscribe to events | Installation and installation repositories are delivered to every App; no extra events are needed |

Then generate a private key, store it **outside the repository** (for example `/run/secrets/devfactory-github-app.pem`, mode 0400, mounted read-only into `web` and `worker`), and set `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET`, `GITHUB_APP_PRIVATE_KEY_FILE` and `GITHUB_APP_WEBHOOK_SECRET`. Settings → GitHub shows "not configured" until all are present. The webhook must be reachable from GitHub over HTTPS.

Linking is verified against GitHub: after installation the user authorises the App, and DEVFACTORY links only installations that `GET /user/installations` returns for that user. This flow has been tested against a simulated GitHub API only (§8); it has not yet been run against a real App.

## 8. Backups

| What | How |
|---|---|
| `TASKFORGE_SECRET_KEY` | Keep a copy in a password manager. Without it stored tokens and AI keys cannot be decrypted (users would have to re-link and re-enter them). |
| Database | SQLite: `docker compose exec web python -c "import sqlite3;s=sqlite3.connect('/data/taskforge.db');d=sqlite3.connect('/data/backup.db');s.backup(d)"`, then copy `/data/backup.db` off the host. Postgres: `docker compose exec postgres pg_dump -U devfactory devfactory > devfactory.sql`. |
| Factory evidence | Volumes `taskforge-output` and `taskforge-runs` (`docker run --rm -v <volume>:/v -v $PWD:/b alpine tar czf /b/<volume>.tgz -C /v .`). |
| Repository clones | Not needed: they can be fetched again from GitHub. |

Restore by stopping the stack, putting the files back into the volumes, and starting it again; migrations bring an older database up to date.

## 9. DEVFACTORY deployment checks (2026-12-06, Linux build container)

| Check | Result |
|---|---|
| `docker compose config` (default and `postgres` profile) | Valid |
| Image build | The `apt-get install git` layer could **not** be built here: this session's network policy blocks `deb.debian.org`. The rest of the image was built from a copy of the Dockerfile without that one step. **Building the real Dockerfile on a normal host has not been verified yet.** |
| `docker compose up` (web + worker, production mode, empty volume) | `web` healthy, migrations applied, worker started after `web` was healthy and polled for jobs |
| Production behaviour in the container | Sign-up, `Secure` cookies off only because the check ran on plain HTTP (`TASKFORGE_COOKIE_SECURE=0`); CSRF enforced (403 without the header); factory registration; strict CSP on `/app` |
| Worker job processing | Job claimed and recorded; it failed with "No such file or directory: 'git'" because that test image had no git, which is why the Dockerfile installs it. `/api/health` now reports `git_available`. |
| Public host | **Not done** (no hosting account). |
