"""DEVFACTORY backend (TaskForge pipeline).

Serves the dashboard (frontend/index.html) and a JSON API over the real
pipeline outputs in ``click-task-factory/output``. Actions start actual
pipeline stages in a background thread; their log lines are kept in a job
record that is persisted to disk, so job history survives a restart.
Nothing here fabricates metrics: missing outputs are returned as ``null`` /
404, and a job is only reported as succeeded when its stage returned without
an exception.

Security model
--------------
* Read endpoints are public unless ``TASKFORGE_PROTECT_READS=1``.
* Every endpoint that changes state or starts work (pipeline actions, AI
  provider tests, candidate reviews) requires ``Authorization: Bearer
  <TASKFORGE_API_TOKEN>``. If no token is configured, those endpoints accept
  only loopback clients (local development).
* ``TASKFORGE_ENV=production`` refuses to start without a token.
* API keys for AI providers are read from the server environment only and
  are never returned by any endpoint.

The original endpoints (repository analysis, inventory, intelligence,
feature discovery, AI batch) are kept.
"""

from __future__ import annotations

import hmac
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import logging
import traceback
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

FACTORY_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = FACTORY_ROOT.parent
if str(FACTORY_ROOT) not in sys.path:
    sys.path.insert(0, str(FACTORY_ROOT))

from taskforge.config import Settings, load_env_file  # noqa: E402

load_env_file()  # <repo>/.env, if present; never overrides the real environment

from taskforge import harbor, llm, pipeline, reports  # noqa: E402

from app.discovery import discover_code_structure  # noqa: E402
from app.feature_discovery import discover_feature_opportunities  # noqa: E402
from app.intelligence import analyze_code_intelligence  # noqa: E402
from app.repository import analyze_repository  # noqa: E402
from app.verification import verify_feature_candidates  # noqa: E402

VERSION = "1.1.0"
LOGGER = logging.getLogger("taskforge.api")
ENVIRONMENT = os.environ.get("TASKFORGE_ENV", "development").strip().lower()


def api_token() -> str | None:
    value = os.environ.get("TASKFORGE_API_TOKEN", "").strip()
    return value or None


if ENVIRONMENT == "production" and not api_token():
    raise RuntimeError("TASKFORGE_ENV=production requires TASKFORGE_API_TOKEN to be set")
if ENVIRONMENT == "production" and not os.environ.get("TASKFORGE_SECRET_KEY", "").strip():
    raise RuntimeError("TASKFORGE_ENV=production requires TASKFORGE_SECRET_KEY (encrypts stored credentials)")

app = FastAPI(
    title="DEVFACTORY",
    description="AI developer platform and coding task factory (built on the TaskForge pipeline)",
    version=VERSION,
    docs_url=None if ENVIRONMENT == "production" else "/api/openapi",
    redoc_url=None,
)

SETTINGS = Settings.from_env()

# SaaS layer (accounts, workspaces, repositories). Imported after .env is loaded.
from app.saas import db as saas_db  # noqa: E402
from app.saas import deps as saas_deps  # noqa: E402
from app.saas.app_setup import install as install_saas  # noqa: E402

install_saas(app, SETTINGS)
if os.environ.get("TASKFORGE_HARBOR") is None:
    candidate = Path(sys.executable).with_name("harbor")
    if candidate.exists():
        SETTINGS.harbor_bin = str(candidate)

DOCS = [
    "README.md",
    "FINAL_REPORT.md",
    "PROJECT_AUDIT.md",
    "AUDIT_REPORT.md",
    "ARCHITECTURE.md",
    "TECHNICAL_DOCUMENTATION.md",
    "TASK_GENERATION_METHODOLOGY.md",
    "VALIDATION_REPORT.md",
    "INSTALLATION_GUIDE.md",
    "DEPLOYMENT.md",
    "DEMO_SCRIPT.md",
    "KNOWN_LIMITATIONS.md",
]

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,80}$")
JOB_RE = re.compile(r"^[0-9a-f]{10}$")
RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TEXT_SUFFIXES = {".md", ".toml", ".sh", ".py", ".json", ".txt", ".patch", ".cfg", ".ini", ".yml", ".yaml", ""}
LOOPBACK = {"127.0.0.1", "::1", "localhost"}

# ------------------------------------------------------------ security


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # The DEVFACTORY pages (/ and /app) load only same-origin files and set styles through the CSSOM,
    # so they get a policy without 'unsafe-inline'. The legacy /factory dashboard still uses inline code.
    inline = "'self' 'unsafe-inline'" if request.url.path == "/factory" else "'self'"
    response.headers.setdefault(
        "Content-Security-Policy",
        f"default-src 'self'; script-src {inline}; style-src {inline}; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    )
    if request.url.path in ("/", "/app", "/factory") or request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def _check_token(request: Request) -> bool:
    token = api_token()
    header = request.headers.get("authorization", "")
    if not token or not header.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), token.encode())


def require_write(request: Request) -> None:
    """Gate for endpoints that change state or start work.

    Accepted: the deployment's bearer token, a signed-in platform admin of the
    SaaS (session cookie + CSRF header), or, with no token configured, a
    loopback client."""
    if request.cookies.get("tf_session") and saas_deps.request_is_platform_admin(request):
        return
    if api_token():
        if not _check_token(request):
            raise HTTPException(status_code=401, detail="missing or invalid API token")
        return
    host = request.client.host if request.client else ""
    if host not in LOOPBACK:
        raise HTTPException(
            status_code=403,
            detail="write operations are only allowed from localhost unless TASKFORGE_API_TOKEN is configured",
        )


def require_read(request: Request) -> None:
    if os.environ.get("TASKFORGE_PROTECT_READS", "").strip() in ("1", "true", "yes") and not _check_token(request):
        raise HTTPException(status_code=401, detail="missing or invalid API token")


def _slug(slug: str) -> str:
    if not SLUG_RE.match(slug) or not (SETTINGS.task_sources / slug / "spec.json").exists():
        raise HTTPException(status_code=404, detail="unknown task")
    return slug


def _read_output(name: str):
    path = SETTINGS.output_dir / name
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{name} has not been generated yet")
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ UI


@app.get("/", include_in_schema=False)
def landing():
    return FileResponse(FACTORY_ROOT / "frontend" / "site" / "index.html")


@app.get("/app", include_in_schema=False)
def saas_app():
    return FileResponse(FACTORY_ROOT / "frontend" / "site" / "app.html")


@app.get("/factory", include_in_schema=False)
def factory_dashboard():
    """The original factory dashboard (unchanged), for the built-in Click project."""
    return FileResponse(FACTORY_ROOT / "frontend" / "index.html")


app.mount("/assets", StaticFiles(directory=FACTORY_ROOT / "frontend" / "site" / "assets", check_dir=False), name="assets")


@app.get("/api/health")
def health():
    """Liveness plus the facts a deployment check needs; no secrets."""
    return {
        "status": "healthy",
        "product": "DEVFACTORY",
        "version": VERSION,
        "environment": ENVIRONMENT,
        "output_dir_writable": os.access(SETTINGS.output_dir, os.W_OK),
        "database": _database_status(),
        "git_available": shutil.which("git") is not None,  # needed to import repositories
    }


def _database_status() -> str:
    try:
        with saas_db.engine().connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        return "ok"
    except Exception as exc:  # reported, not raised: health must answer
        LOGGER.warning("database check failed: %s", type(exc).__name__)
        return "unavailable"


@app.get("/api/auth/status")
def auth_status():
    return {
        "token_configured": api_token() is not None,
        "write_mode": "token" if api_token() else "localhost-only",
        "reads_protected": os.environ.get("TASKFORGE_PROTECT_READS", "").strip() in ("1", "true", "yes"),
        "environment": ENVIRONMENT,
    }


@app.post("/api/auth/check", dependencies=[Depends(require_write)])
def auth_check():
    return {"authorized": True}


# ------------------------------------------------------------ system

_HARBOR_CACHE: dict = {}


def _docker_status() -> dict:
    exe = shutil.which(SETTINGS.docker_bin)
    if not exe:
        return {"available": False, "error": f"'{SETTINGS.docker_bin}' not found on PATH"}
    try:
        out = subprocess.run(
            [exe, "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True, timeout=8
        )
        if out.returncode != 0:
            return {"available": False, "error": (out.stderr or out.stdout).strip()[-300:]}
        ps = subprocess.run([exe, "ps", "-q"], capture_output=True, text=True, timeout=8)
        compose = subprocess.run([exe, "compose", "version", "--short"], capture_output=True, text=True, timeout=8)
        return {
            "available": True,
            "server_version": out.stdout.strip(),
            "compose_version": compose.stdout.strip() if compose.returncode == 0 else None,
            "running_containers": len([x for x in ps.stdout.split() if x]) if ps.returncode == 0 else None,
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}


def _harbor_version() -> str | None:
    cached = _HARBOR_CACHE.get("v")
    if cached and time.time() - cached[1] < 60:
        return cached[0]
    v = harbor.harbor_version(SETTINGS)
    _HARBOR_CACHE["v"] = (v, time.time())
    return v


@app.get("/api/system", dependencies=[Depends(require_read)])
def system():
    return {
        "checked_at": _now(),
        "version": VERSION,
        "environment": ENVIRONMENT,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "harbor": {"binary": SETTINGS.harbor_bin, "version": _harbor_version()},
        "docker": _docker_status(),
        "storage": {
            "output_dir": str(SETTINGS.output_dir.relative_to(FACTORY_ROOT))
            if _inside(SETTINGS.output_dir, FACTORY_ROOT)
            else "external",
            "output_dir_writable": os.access(SETTINGS.output_dir, os.W_OK),
            "jobs_file_exists": JOBS_FILE.exists(),
        },
        "auth": auth_status(),
        "ai": llm.provider_status(),
    }


# ------------------------------------------------------------ results


@app.get("/api/overview", dependencies=[Depends(require_read)])
def overview():
    data = reports.overview(SETTINGS)
    data["jobs"] = [_job_summary(j) for j in _sorted_jobs()[:10]]
    data["ai"] = llm.provider_status()
    data["export"] = _manifest_summary()
    return data


@app.get("/api/analysis", dependencies=[Depends(require_read)])
def analysis():
    return _read_output("repository_analysis.json")


@app.get("/api/discovery", dependencies=[Depends(require_read)])
def discovery():
    return _read_output("feature_discovery.json")


@app.get("/api/diversity", dependencies=[Depends(require_read)])
def diversity():
    return _read_output("task_diversity_report.json")


@app.get("/api/validation", dependencies=[Depends(require_read)])
def validation():
    return _read_output("validation_report.json")


@app.get("/api/regression", dependencies=[Depends(require_read)])
def regression_report():
    v = _read_output("validation_report.json")
    return {
        slug: {"run_id": e.get("run_id", v.get("run_id")), "regression": e.get("regression")}
        for slug, e in v["tasks"].items()
    }


@app.get("/api/history", dependencies=[Depends(require_read)])
def history():
    return reports.history(SETTINGS)


@app.get("/api/tasks", dependencies=[Depends(require_read)])
def tasks():
    return reports.overview(SETTINGS)["tasks"]


@app.get("/api/tasks/{slug}", dependencies=[Depends(require_read)])
def task(slug: str):
    return reports.task_details(SETTINGS, _slug(slug))


@app.get("/api/tasks/{slug}/files", dependencies=[Depends(require_read)])
def task_files(slug: str):
    package = SETTINGS.packages_dir / _slug(slug)
    if not package.exists():
        raise HTTPException(status_code=404, detail="package has not been built")
    files = []
    for f in sorted(package.rglob("*")):
        if f.is_file():
            rel = f.relative_to(package).as_posix()
            files.append({"path": rel, "size": f.stat().st_size, "text": f.suffix in TEXT_SUFFIXES and f.stat().st_size < 512_000})
    return files


@app.get("/api/tasks/{slug}/files/{path:path}", dependencies=[Depends(require_read)], response_class=PlainTextResponse)
def task_file(slug: str, path: str):
    package = SETTINGS.packages_dir / _slug(slug)
    target = package / path
    if ".." in Path(path).parts or not _inside(target, package) or not target.is_file():
        raise HTTPException(status_code=404, detail="file not found in package")
    if target.suffix not in TEXT_SUFFIXES or target.stat().st_size >= 512_000:
        raise HTTPException(status_code=415, detail="binary or large file; download the package instead")
    return target.read_text(encoding="utf-8", errors="replace")


@app.get("/api/tasks/{slug}/download", dependencies=[Depends(require_read)])
def task_download(slug: str):
    slug = _slug(slug)
    package = SETTINGS.packages_dir / slug
    if not (package / "task.toml").exists():
        raise HTTPException(status_code=404, detail="package has not been built")
    quality = _read_json(SETTINGS.output_dir / "quality" / f"{slug}.json", None)
    if not quality or not quality.get("accepted"):
        raise HTTPException(status_code=409, detail="package was rejected by the quality gate; only accepted packages can be downloaded")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(package.rglob("*")):
            if f.is_file():
                zf.write(f, Path(slug) / f.relative_to(package))
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'}
    )


@app.get("/api/tasks/{slug}/evidence/{agent}", dependencies=[Depends(require_read)], response_class=PlainTextResponse)
def task_evidence(slug: str, agent: Literal["nop", "oracle", "baseline"], stream: Literal["test", "feature", "regression"] = "test"):
    slug = _slug(slug)
    v = _read_json(SETTINGS.output_dir / "validation_report.json", {}).get("tasks", {}).get(slug)
    if not v:
        raise HTTPException(status_code=404, detail="task has not been validated")
    run_id = v.get("run_id")
    if agent == "baseline":
        folder = SETTINGS.validation_dir / str(run_id) / slug / "baseline_untouched"
        names = {"test": "regression-stdout.txt", "feature": "feature-stdout.txt", "regression": "regression-stdout.txt"}
    else:
        trial = (v.get(agent) or {}).get("trial_dir")
        if not trial:
            raise HTTPException(status_code=404, detail=f"no {agent} trial recorded")
        folder = Path(trial) / "verifier"
        names = {"test": "test-stdout.txt", "feature": "feature-stdout.txt", "regression": "regression-stdout.txt"}
    target = folder / names[stream]
    if not _inside(target, SETTINGS.validation_dir) or not target.exists():
        raise HTTPException(status_code=404, detail="evidence file not found")
    text = target.read_text(encoding="utf-8", errors="replace")
    return text[-200_000:]


@app.get("/api/docs", dependencies=[Depends(require_read)])
def docs_index():
    return [{"name": d, "available": (REPO_ROOT / d).exists()} for d in DOCS]


@app.get("/api/docs/{name}", response_class=PlainTextResponse, dependencies=[Depends(require_read)])
def doc(name: str):
    if name not in DOCS or not (REPO_ROOT / name).exists():
        raise HTTPException(status_code=404, detail="document not found")
    return (REPO_ROOT / name).read_text(encoding="utf-8")


# ------------------------------------------------------------ AI providers

PROVIDER_TESTS = SETTINGS.output_dir / "ai_provider_tests.jsonl"


@app.get("/api/ai/providers", dependencies=[Depends(require_read)])
def ai_providers():
    status = llm.provider_status()
    last = {}
    if PROVIDER_TESTS.exists():
        for line in PROVIDER_TESTS.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                last[rec["provider"]] = rec
    status["last_tests"] = last
    return status


@app.post("/api/ai/providers/{provider}/test", dependencies=[Depends(require_write)])
def ai_provider_test(provider: Literal["groq", "anthropic"]):
    result = llm.check_provider(provider)
    result["tested_at"] = _now()
    PROVIDER_TESTS.parent.mkdir(parents=True, exist_ok=True)
    with PROVIDER_TESTS.open("a") as fh:
        fh.write(json.dumps(result) + "\n")
    return result


# ------------------------------------------------------------ candidate review

REVIEWS_FILE = SETTINGS.output_dir / "candidate_reviews.json"


class Review(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    decision: Literal["approved", "rejected", "needs_changes"]
    note: str = Field(default="", max_length=1000)


@app.get("/api/discovery/reviews", dependencies=[Depends(require_read)])
def reviews():
    return _read_json(REVIEWS_FILE, {})


@app.post("/api/discovery/reviews", dependencies=[Depends(require_write)])
def add_review(review: Review):
    disc = _read_output("feature_discovery.json")
    titles = {c["title"] for c in disc["candidates"]}
    if review.title not in titles:
        raise HTTPException(status_code=404, detail="no candidate with that title in the current discovery report")
    with _LOCK:
        data = _read_json(REVIEWS_FILE, {})
        entry = {"decision": review.decision, "note": review.note.strip(), "at": _now()}
        data[review.title] = {**entry, "history": (data.get(review.title, {}).get("history", []) + [entry])[-20:]}
        _write_json(REVIEWS_FILE, data)
    return data[review.title]


# ------------------------------------------------------------ actions

JOBS_FILE = Path(os.environ.get("TASKFORGE_JOBS_FILE") or SETTINGS.output_dir / "jobs.json")
MAX_JOBS = 200
MAX_LOG_LINES = 3000
_LOCK = threading.RLock()
JOBS: dict[str, dict] = {}
ACTIONS = ("analyze", "discover", "build", "diversity", "validate", "export", "pipeline")


class ActionParams(BaseModel):
    only: list[str] | None = Field(default=None, max_length=20)
    mode: Literal["auto", "stored", "live"] = "auto"
    run_id: str | None = Field(default=None, max_length=64)


def _load_jobs() -> None:
    data = _read_json(JOBS_FILE, [])
    for job in data if isinstance(data, list) else []:
        if job.get("status") == "running":
            job["status"] = "interrupted"
            job["error"] = "the server stopped while this job was running"
            job["finished_at"] = job.get("finished_at") or _now()
        JOBS[job["id"]] = job


def _sorted_jobs() -> list[dict]:
    return sorted(JOBS.values(), key=lambda j: j["started_at"], reverse=True)


def _save_jobs() -> None:
    with _LOCK:
        jobs = _sorted_jobs()[:MAX_JOBS]
        for j in jobs:
            j["log"] = j["log"][-MAX_LOG_LINES:]
        _write_json(JOBS_FILE, jobs)


def _job_summary(job: dict) -> dict:
    return {k: v for k, v in job.items() if k != "log"}


def _summarize(action: str, result) -> dict | None:
    if action == "validate" and isinstance(result, dict):
        return {
            "run_id": result.get("run_id"),
            "all_valid": result.get("all_valid"),
            "tasks": {s: {"nop": e["nop"]["reward"], "oracle": e["oracle"]["reward"], "valid": e["valid"]}
                      for s, e in result.get("tasks", {}).items() if e.get("run_id") == result.get("run_id")},
        }
    if action == "build" and isinstance(result, dict):
        return {s: {"accepted": q["accepted"], "score": q["score"], "blocking_failures": q["blocking_failures"]} for s, q in result.items()}
    if action == "discover" and isinstance(result, dict):
        return {"mode": result.get("mode"), "live_llm_used": result.get("live_llm_used"),
                "status_counts": result.get("status_counts"), "sources": result.get("sources")}
    if action == "diversity" and isinstance(result, dict):
        return {"selected": result.get("selected"), "selected_pairs_max_mean": result.get("selected_pairs_max_mean")}
    if action == "pipeline" and isinstance(result, dict):
        return result
    if isinstance(result, Path):
        return {"path": str(result)}
    if isinstance(result, dict):
        return {"keys": list(result.keys())[:20]}
    return None


def _execute(action: str, params: ActionParams, log):
    from taskforge import export

    if action == "analyze":
        return pipeline.stage_analyze(SETTINGS, log)
    if action == "discover":
        return pipeline.stage_discover(SETTINGS, log, params.mode)
    if action == "build":
        return pipeline.stage_build(SETTINGS, log, params.only)
    if action == "diversity":
        return pipeline.stage_diversity(SETTINGS, log)
    if action == "validate":
        return pipeline.stage_validate(SETTINGS, log, params.only, params.run_id)
    if action == "export":
        export.export(SETTINGS, log)
        return {"path": "submission/", "zip": "submission.zip", **_manifest_summary()}
    if action == "pipeline":
        record = pipeline.run_all(SETTINGS, log)
        if record["ok"]:
            log("pipeline: all stages ok; exporting submission")
            export.export(SETTINGS, log)
            record["export"] = _manifest_summary()
        else:
            raise RuntimeError(f"pipeline stopped: {[s for s in record['stages'] if s['status'] == 'error']}")
        return {"stages": record["stages"], "ok": record["ok"], "export": record.get("export")}
    raise ValueError(action)


def _run_job(job_id: str) -> None:
    job = JOBS[job_id]
    last_save = [0.0]

    def log(msg: str) -> None:
        job["log"].append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")
        if time.time() - last_save[0] > 3:
            last_save[0] = time.time()
            _save_jobs()

    try:
        result = _execute(job["action"], ActionParams(**job["params"]), log)
        job["result"] = _summarize(job["action"], result)
        if job["action"] == "validate" and isinstance(result, dict) and not result.get("all_valid"):
            job["status"] = "completed_with_issues"
            job["error"] = "validation finished but not every selected task is valid"
        else:
            job["status"] = "succeeded"
    except Exception as exc:
        job["status"] = "failed"
        job["error"] = f"{type(exc).__name__}: {exc}"
        tb = traceback.format_exc()
        LOGGER.error("job %s (%s) failed\n%s", job_id, job["action"], tb)
        if ENVIRONMENT == "production":
            # Tracebacks carry server paths; keep them in the server log only.
            job["log"].append(f"{type(exc).__name__}: {exc} (traceback in the server log)")
        else:
            job["log"].append(tb[-3000:])
    finally:
        job["finished_at"] = _now()
        _save_jobs()


def _start(action: str, params: ActionParams, retry_of: str | None = None) -> dict:
    if action not in ACTIONS:
        raise HTTPException(status_code=404, detail=f"unknown action {action}")
    if params.only:
        bad = [s for s in params.only if not SLUG_RE.match(s) or not (SETTINGS.task_sources / s / "spec.json").exists()]
        if bad:
            raise HTTPException(status_code=422, detail=f"unknown task(s): {bad}")
    if params.run_id and not RUN_RE.match(params.run_id):
        raise HTTPException(status_code=422, detail="run_id may contain letters, digits, '.', '_' and '-' only")
    # Pre-flight: stages that execute containers must not run (and overwrite
    # recorded results with environment errors) where Docker/Harbor are absent.
    if action in ("build", "validate", "pipeline"):
        docker = _docker_status()
        if not docker["available"]:
            raise HTTPException(status_code=503, detail=f"{action} needs a reachable Docker daemon on this server: {docker.get('error')}")
    if action in ("validate", "pipeline") and _harbor_version() is None:
        raise HTTPException(status_code=503, detail=f"{action} needs the Harbor CLI on this server ({SETTINGS.harbor_bin} not found)")
    with _LOCK:
        running = [j for j in JOBS.values() if j["status"] == "running"]
        if running:
            raise HTTPException(status_code=409, detail=f"another pipeline action is running ({running[0]['action']}, job {running[0]['id']})")
        job_id = uuid.uuid4().hex[:10]
        JOBS[job_id] = {
            "id": job_id,
            "action": action,
            "params": params.model_dump(),
            "status": "running",
            "started_at": _now(),
            "retry_of": retry_of,
            "log": [],
        }
        _save_jobs()
    threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
    return _job_summary(JOBS[job_id])


@app.post("/api/actions/{action}", dependencies=[Depends(require_write)])
def start_action(action: str, params: ActionParams | None = Body(default=None)):
    return _start(action, params or ActionParams())


@app.get("/api/actions", dependencies=[Depends(require_read)])
def list_jobs(limit: int = 50):
    limit = max(1, min(limit, MAX_JOBS))
    return [_job_summary(j) | {"log_tail": j["log"][-5:]} for j in _sorted_jobs()[:limit]]


@app.get("/api/actions/job/{job_id}", dependencies=[Depends(require_read)])
def job_status(job_id: str):
    if not JOB_RE.match(job_id) or job_id not in JOBS:
        raise HTTPException(status_code=404, detail="unknown job")
    return JOBS[job_id]


@app.post("/api/actions/job/{job_id}/retry", dependencies=[Depends(require_write)])
def retry_job(job_id: str):
    if not JOB_RE.match(job_id) or job_id not in JOBS:
        raise HTTPException(status_code=404, detail="unknown job")
    job = JOBS[job_id]
    if job["status"] not in ("failed", "interrupted", "completed_with_issues"):
        raise HTTPException(status_code=409, detail=f"only failed or interrupted jobs can be retried (status: {job['status']})")
    return _start(job["action"], ActionParams(**job.get("params", {})), retry_of=job_id)


_load_jobs()

# ------------------------------------------------------------ export


def _manifest_summary() -> dict | None:
    path = REPO_ROOT / "submission" / "MANIFEST.json"
    data = _read_json(path, None)
    if not data:
        return None
    zip_path = REPO_ROOT / "submission.zip"
    sha = REPO_ROOT / "submission.zip.sha256"
    return {
        **{k: v for k, v in data.items() if k != "files"},
        "file_count": len(data.get("files", {})),
        "zip": {
            "available": zip_path.exists(),
            "bytes": zip_path.stat().st_size if zip_path.exists() else None,
            "sha256": sha.read_text().split()[0] if sha.exists() else None,
        },
    }


@app.get("/api/export/manifest", dependencies=[Depends(require_read)])
def export_manifest():
    summary = _manifest_summary()
    if summary is None:
        raise HTTPException(status_code=404, detail="submission has not been exported yet")
    return summary


@app.get("/api/export/files", dependencies=[Depends(require_read)])
def export_files():
    data = _read_json(REPO_ROOT / "submission" / "MANIFEST.json", None)
    if not data:
        raise HTTPException(status_code=404, detail="submission has not been exported yet")
    return [{"path": p, **(v if isinstance(v, dict) else {"sha256": v})} for p, v in data["files"].items()]


@app.get("/api/export/download", dependencies=[Depends(require_read)])
def export_download():
    path = REPO_ROOT / "submission.zip"
    if not path.exists():
        raise HTTPException(status_code=404, detail="submission.zip has not been generated; run the export first")
    return FileResponse(path, media_type="application/zip", filename="submission.zip")


# ------------------------------------------- original (pre-audit) endpoints


@app.get("/api/repository/analyze", dependencies=[Depends(require_read)])
def repository_analysis():
    try:
        return analyze_repository()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/inventory", dependencies=[Depends(require_read)])
def repository_inventory():
    try:
        return discover_code_structure()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/intelligence", dependencies=[Depends(require_read)])
def repository_intelligence():
    try:
        return analyze_code_intelligence()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/features/discover", dependencies=[Depends(require_read)])
def feature_discovery():
    try:
        return discover_feature_opportunities()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/ai/discovery-batch", dependencies=[Depends(require_read)])
def get_discovery_batch():
    batch_file = FACTORY_ROOT / "generated-tasks" / "discovery-batch.json"
    if not batch_file.exists():
        raise HTTPException(status_code=404, detail="Discovery batch not found.")
    return json.loads(batch_file.read_text(encoding="utf-8-sig"))


@app.get("/api/ai/verify-batch", dependencies=[Depends(require_read)])
def verify_discovery_batch():
    batch_file = FACTORY_ROOT / "generated-tasks" / "discovery-batch.json"
    if not batch_file.exists():
        raise HTTPException(status_code=404, detail="Discovery batch not found.")
    discovery = json.loads(batch_file.read_text(encoding="utf-8-sig"))
    return verify_feature_candidates(discovery["candidates"])
