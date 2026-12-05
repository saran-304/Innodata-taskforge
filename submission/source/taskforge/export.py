"""Module I - Export and submission packaging.

Copies the runnable source, the five selected Harbor packages, validation
evidence, reports and documentation into ``<repo>/submission`` and writes a
manifest with SHA-256 hashes. Secrets and virtual environments are excluded
and the result is scanned for credential-like strings.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from taskforge.config import Settings

EXCLUDE_DIRS = {".venv", ".venv312", "venv", "__pycache__", ".pytest_cache", ".work", "node_modules", ".ruff_cache"}
EXCLUDE_FILES = {".env"}
SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{32,}"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]
FORBIDDEN_NAMES = {".env", "id_rsa", "credentials.json"}

DOCS = [
    "README.md",
    "FINAL_REPORT.md",
    "PROJECT_AUDIT.md",
    "DEPLOYMENT.md",
    "AUDIT_REPORT.md",
    "ARCHITECTURE.md",
    "TECHNICAL_DOCUMENTATION.md",
    "TASK_GENERATION_METHODOLOGY.md",
    "VALIDATION_REPORT.md",
    "INSTALLATION_GUIDE.md",
    "DEMO_SCRIPT.md",
    "KNOWN_LIMITATIONS.md",
]


def _ignore(directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n in EXCLUDE_DIRS or n in EXCLUDE_FILES or n.endswith(".pyc")}


SOURCE_ITEMS = (
    "taskforge", "backend", "frontend", "task_sources", "vendor", "tests_pipeline", "tests_frontend", "scripts",
    "discovery_review.json", "requirements.txt", "requirements-legacy-ai.txt", "requirements-web.txt",
    "pyproject.toml", "run_demo.sh",
)
DEPLOYMENT_ITEMS = ("Dockerfile", "docker-compose.yml", ".dockerignore", ".env.example", ".gitattributes")


def _copy_required(src: Path, dst: Path) -> None:
    """Copy a file or tree that the submission must contain; fail loudly if it is missing."""
    if not src.exists():
        raise FileNotFoundError(f"export: required item missing: {src}")
    _copy(src, dst)


def _copy(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)
    elif src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def export(settings: Settings, log: Callable[[str], None] = print) -> Path:
    root = settings.factory_root
    repo_root = root.parent
    dest = repo_root / "submission"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir()

    validation = json.loads((settings.output_dir / "validation_report.json").read_text())
    diversity = json.loads((settings.output_dir / "task_diversity_report.json").read_text())
    selected = diversity["selected"]

    # 1. source
    src = dest / "source"
    for item in SOURCE_ITEMS:
        _copy_required(root / item, src / item)
    # Deployment files live at the repository root (they build from it), so
    # they are shipped together under deployment/.
    for item in DEPLOYMENT_ITEMS:
        _copy_required(repo_root / item, dest / "deployment" / item)
    for batch in settings.discovery_batches:
        _copy(batch, src / "generated-tasks" / batch.name)

    # 2. tasks
    index = []
    for n, slug in enumerate(selected, 1):
        name = f"task_{n:02d}"
        _copy(settings.packages_dir / slug, dest / "generated_tasks" / name / slug)
        v = validation["tasks"].get(slug, {})
        index.append({
            "folder": f"generated_tasks/{name}/{slug}",
            "task": slug,
            "harbor_lint_passed": v.get("lint", {}).get("passed"),
            "nop_reward": v.get("nop", {}).get("reward"),
            "oracle_reward": v.get("oracle", {}).get("reward"),
            "valid": v.get("valid"),
            "validation_run": v.get("run_id", validation.get("run_id")),
            "regression_no_new_failures": (v.get("regression") or {}).get("no_new_failures"),
        })
    (dest / "generated_tasks" / "INDEX.json").write_text(json.dumps(index, indent=2) + "\n")

    # 3/4/5. validation evidence (new run + untouched legacy evidence)
    # Each selected task's evidence comes from the run that produced its
    # current result (runs can differ after a partial re-validation).
    for item in index:
        run_id = item["validation_run"]
        if not run_id:
            continue
        run_root = settings.validation_dir / run_id
        _copy(run_root / item["task"], dest / "validation" / "taskforge_runs" / run_id / item["task"])
        _copy(run_root / "validation_summary.json", dest / "validation" / "taskforge_runs" / run_id / "validation_summary.json")
    _copy(root / "validation", dest / "validation" / "legacy_2026-12-03" / "validation")
    _copy(root / "evidence", dest / "validation" / "legacy_2026-12-03" / "evidence")
    if (dest / "validation" / "legacy_2026-12-03" / "validation" / "runs").exists():
        shutil.rmtree(dest / "validation" / "legacy_2026-12-03" / "validation" / "runs")

    # sample outputs / reports
    _copy(settings.output_dir, dest / "reports")

    # documentation
    for doc in DOCS:
        _copy_required(repo_root / doc, dest / "documentation" / doc)
    _copy_required(repo_root / "DEMO_SCRIPT.md", dest / "demo" / "DEMO_SCRIPT.md")
    _copy(root / "run_demo.sh", dest / "demo" / "run_demo.sh")
    _copy_required(repo_root / "docs" / "screenshots", dest / "demo" / "screenshots")

    findings = scan_for_secrets(dest)
    if findings:
        shutil.rmtree(dest)
        raise RuntimeError(f"export aborted, credential-like strings found: {findings}")

    manifest = {
        "schema": "taskforge/manifest/v2",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_commit": settings.baseline_commit,
        "selected_tasks": index,
        "validation_runs": sorted({i["validation_run"] for i in index if i["validation_run"]}),
        "all_valid": validation["all_valid"],
        "credential_scan": {"patterns": len(SECRET_PATTERNS), "forbidden_names": sorted(FORBIDDEN_NAMES), "findings": 0},
        "files": {},
    }
    sums = []
    for f in sorted(dest.rglob("*")):
        if f.is_file():
            rel = f.relative_to(dest).as_posix()
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            manifest["files"][rel] = {"sha256": digest, **_trace(rel, index)}
            sums.append(f"{digest}  {rel}")
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (dest / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n")
    log(f"export: {len(manifest['files'])} files, tasks={[i['task'] for i in index]}")

    zip_path = repo_root / "submission.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(dest.rglob("*")):
            if f.is_file():
                zf.write(f, Path("submission") / f.relative_to(dest))
    zip_digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (repo_root / "submission.zip.sha256").write_text(f"{zip_digest}  submission.zip\n")
    log(f"export: wrote {zip_path.name} ({zip_path.stat().st_size} bytes, sha256 {zip_digest[:16]}...)")
    return dest


def _trace(rel: str, index: list[dict]) -> dict:
    """Tie a file to the task and validation run it belongs to, where it does."""
    for item in index:
        if f"/{item['task']}/" in f"/{rel}" or rel.startswith(item["folder"]):
            return {"task": item["task"], "validation_run": item["validation_run"]}
    return {}


def scan_for_secrets(path: Path) -> list[str]:
    hits = []
    for f in path.rglob("*"):
        if f.name in FORBIDDEN_NAMES or (f.is_dir() and f.name in EXCLUDE_DIRS):
            hits.append(f"{f.relative_to(path)}: forbidden file or directory")
            continue
        if not f.is_file() or f.suffix in {".whl", ".gz", ".xml"} or f.stat().st_size > 5_000_000:
            continue
        text = f.read_text(errors="ignore")
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                hits.append(f"{f.relative_to(path)}: {pat.pattern}")
    return hits
