"""TaskForge AI backend.

Serves the dashboard (frontend/index.html) and a JSON API over the real
pipeline outputs in ``click-task-factory/output``. Actions start actual
pipeline stages in a background thread; their log lines are streamed from
the job record. Nothing here fabricates metrics: missing outputs are
returned as ``null`` / 404.

The original endpoints (repository analysis, inventory, intelligence,
feature discovery, AI batch) are kept.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

FACTORY_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = FACTORY_ROOT.parent
if str(FACTORY_ROOT) not in sys.path:
    sys.path.insert(0, str(FACTORY_ROOT))

from taskforge import pipeline, reports  # noqa: E402
from taskforge.config import Settings  # noqa: E402

from app.discovery import discover_code_structure  # noqa: E402
from app.feature_discovery import discover_feature_opportunities  # noqa: E402
from app.intelligence import analyze_code_intelligence  # noqa: E402
from app.repository import analyze_repository  # noqa: E402
from app.verification import verify_feature_candidates  # noqa: E402

app = FastAPI(
    title="TaskForge AI",
    description="Automated Software Engineering Benchmark Factory (pallets/click)",
    version="1.0.0",
)

SETTINGS = Settings.from_env()
if os.environ.get("TASKFORGE_HARBOR") is None:
    candidate = Path(sys.executable).with_name("harbor")
    if candidate.exists():
        SETTINGS.harbor_bin = str(candidate)

DOCS = [
    "README.md",
    "AUDIT_REPORT.md",
    "ARCHITECTURE.md",
    "TECHNICAL_DOCUMENTATION.md",
    "TASK_GENERATION_METHODOLOGY.md",
    "VALIDATION_REPORT.md",
    "INSTALLATION_GUIDE.md",
    "DEMO_SCRIPT.md",
    "KNOWN_LIMITATIONS.md",
]


def _read_output(name: str):
    path = SETTINGS.output_dir / name
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{name} has not been generated yet")
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ UI


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FACTORY_ROOT / "frontend" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "healthy", "product": "TaskForge AI", "version": app.version}


# ------------------------------------------------------------ results


@app.get("/api/overview")
def overview():
    return reports.overview(SETTINGS)


@app.get("/api/analysis")
def analysis():
    return _read_output("repository_analysis.json")


@app.get("/api/discovery")
def discovery():
    return _read_output("feature_discovery.json")


@app.get("/api/diversity")
def diversity():
    return _read_output("task_diversity_report.json")


@app.get("/api/validation")
def validation():
    return _read_output("validation_report.json")


@app.get("/api/history")
def history():
    return reports.history(SETTINGS)


@app.get("/api/tasks/{slug}")
def task(slug: str):
    if not (SETTINGS.task_sources / slug / "spec.json").exists():
        raise HTTPException(status_code=404, detail="unknown task")
    return reports.task_details(SETTINGS, slug)


@app.get("/api/docs")
def docs_index():
    return [{"name": d, "available": (REPO_ROOT / d).exists()} for d in DOCS]


@app.get("/api/docs/{name}", response_class=PlainTextResponse)
def doc(name: str):
    if name not in DOCS or not (REPO_ROOT / name).exists():
        raise HTTPException(status_code=404, detail="document not found")
    return (REPO_ROOT / name).read_text(encoding="utf-8")


# ------------------------------------------------------------ actions

JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()
ACTIONS = {
    "analyze": lambda log: pipeline.stage_analyze(SETTINGS, log),
    "discover": lambda log: pipeline.stage_discover(SETTINGS, log),
    "build": lambda log: pipeline.stage_build(SETTINGS, log),
    "diversity": lambda log: pipeline.stage_diversity(SETTINGS, log),
    "validate": lambda log: pipeline.stage_validate(SETTINGS, log),
    "export": None,  # resolved lazily below
}


def _run_job(job_id: str, action: str) -> None:
    job = JOBS[job_id]

    def log(msg: str) -> None:
        job["log"].append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}")

    try:
        if action == "export":
            from taskforge import export

            path = export.export(SETTINGS, log)
            job["result"] = {"path": str(path)}
        else:
            result = ACTIONS[action](log)
            job["result"] = {"keys": list(result.keys())[:20]} if isinstance(result, dict) else None
        job["status"] = "succeeded"
    except Exception as exc:
        job["status"] = "failed"
        job["error"] = f"{type(exc).__name__}: {exc}"
        job["log"].append(traceback.format_exc()[-2000:])
    finally:
        job["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.post("/api/actions/{action}")
def start_action(action: str):
    if action not in ACTIONS:
        raise HTTPException(status_code=404, detail=f"unknown action {action}")
    with _LOCK:
        if any(j["status"] == "running" for j in JOBS.values()):
            raise HTTPException(status_code=409, detail="another pipeline action is running")
        job_id = uuid.uuid4().hex[:10]
        JOBS[job_id] = {
            "id": job_id,
            "action": action,
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "log": [],
        }
    threading.Thread(target=_run_job, args=(job_id, action), daemon=True).start()
    return JOBS[job_id]


@app.get("/api/actions")
def list_jobs():
    return sorted(JOBS.values(), key=lambda j: j["started_at"], reverse=True)


@app.get("/api/actions/job/{job_id}")
def job_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(status_code=404, detail="unknown job")
    return JOBS[job_id]


@app.get("/api/export/manifest")
def export_manifest():
    path = REPO_ROOT / "submission" / "MANIFEST.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="submission has not been exported yet")
    data = json.loads(path.read_text())
    return {**{k: v for k, v in data.items() if k != "files"}, "file_count": len(data["files"])}


# ------------------------------------------- original (pre-audit) endpoints


@app.get("/api/repository/analyze")
def repository_analysis():
    try:
        return analyze_repository()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/inventory")
def repository_inventory():
    try:
        return discover_code_structure()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/repository/intelligence")
def repository_intelligence():
    try:
        return analyze_code_intelligence()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/features/discover")
def feature_discovery():
    try:
        return discover_feature_opportunities()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/api/ai/discovery-batch")
def get_discovery_batch():
    batch_file = FACTORY_ROOT / "generated-tasks" / "discovery-batch.json"
    if not batch_file.exists():
        raise HTTPException(status_code=404, detail="Discovery batch not found.")
    return json.loads(batch_file.read_text(encoding="utf-8-sig"))


@app.get("/api/ai/verify-batch")
def verify_discovery_batch():
    batch_file = FACTORY_ROOT / "generated-tasks" / "discovery-batch.json"
    if not batch_file.exists():
        raise HTTPException(status_code=404, detail="Discovery batch not found.")
    discovery = json.loads(batch_file.read_text(encoding="utf-8-sig"))
    return verify_feature_candidates(discovery["candidates"])
