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
]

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


def _ignore(directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n in EXCLUDE_DIRS or n in EXCLUDE_FILES or n.endswith(".pyc")}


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
    for item in ("taskforge", "backend", "frontend", "task_sources", "vendor", "tests_pipeline",
                 "discovery_review.json", "requirements.txt", "pyproject.toml", "run_demo.sh"):
        _copy(root / item, src / item)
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
        })
    (dest / "generated_tasks" / "INDEX.json").write_text(json.dumps(index, indent=2) + "\n")

    # 3/4/5. validation evidence (new run + untouched legacy evidence)
    run_root = Path(validation["evidence_root"])
    _copy(run_root, dest / "validation" / "taskforge_run" / run_root.name)
    _copy(root / "validation", dest / "validation" / "legacy_2026-12-03" / "validation")
    _copy(root / "evidence", dest / "validation" / "legacy_2026-12-03" / "evidence")
    if (dest / "validation" / "legacy_2026-12-03" / "validation" / "runs").exists():
        shutil.rmtree(dest / "validation" / "legacy_2026-12-03" / "validation" / "runs")

    # sample outputs / reports
    _copy(settings.output_dir, dest / "reports")

    # documentation
    for doc in DOCS:
        _copy(repo_root / doc, dest / "documentation" / doc)
    _copy(repo_root / "DEMO_SCRIPT.md", dest / "demo" / "DEMO_SCRIPT.md")
    _copy(root / "run_demo.sh", dest / "demo" / "run_demo.sh")

    findings = scan_for_secrets(dest)
    if findings:
        shutil.rmtree(dest)
        raise RuntimeError(f"export aborted, credential-like strings found: {findings}")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_commit": settings.baseline_commit,
        "selected_tasks": index,
        "validation_run": validation["run_id"],
        "all_valid": validation["all_valid"],
        "files": {},
    }
    for f in sorted(dest.rglob("*")):
        if f.is_file():
            manifest["files"][f.relative_to(dest).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    log(f"export: {len(manifest['files'])} files, tasks={[i['task'] for i in index]}")
    return dest


def scan_for_secrets(path: Path) -> list[str]:
    hits = []
    for f in path.rglob("*"):
        if not f.is_file() or f.suffix in {".whl", ".gz", ".xml"} or f.stat().st_size > 5_000_000:
            continue
        text = f.read_text(errors="ignore")
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                hits.append(f"{f.relative_to(path)}: {pat.pattern}")
    return hits
