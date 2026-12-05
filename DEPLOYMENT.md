# Deployment

**Status:** the deployment artefacts exist, and the container was built and checked locally (§5, with the exact output in [VALIDATION_REPORT.md §8](VALIDATION_REPORT.md#8-deployment-check)). **The app has not been deployed to any public host**, because no hosting account or credentials were available in the build session. There is no public URL.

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
docker compose up -d --build                                  # TASKFORGE_PORT=8001 in .env to use another host port
curl -fsS http://127.0.0.1:8000/api/health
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
