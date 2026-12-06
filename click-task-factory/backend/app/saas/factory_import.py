"""Register the existing Click factory (tasks, quality, Harbor runs) in a workspace.

Read-only with respect to the factory: it reads ``task_sources/*/spec.json``,
``output/quality/*.json`` and ``validation/runs/*/validation_summary.json`` and
writes database rows that *reference* those files (relative paths). Nothing in
the factory, its packages or its evidence is copied, moved or modified.
Idempotent: running it again updates the same rows.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas.models import CodingTask, ConnectedRepository, RepositoryCommit, ValidationResult, ValidationRun
from taskforge.config import Settings

BUILTIN_FULL_NAME = "pallets/click"


def _rel(settings: Settings, path: Path) -> str:
    try:
        return path.resolve().relative_to(settings.factory_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def import_factory(db: Session, workspace_id: int, settings: Settings, user_id: int | None = None) -> dict:
    repo = db.scalar(
        select(ConnectedRepository).where(
            ConnectedRepository.workspace_id == workspace_id, ConnectedRepository.full_name == BUILTIN_FULL_NAME
        )
    )
    if repo is None:
        repo = ConnectedRepository(
            workspace_id=workspace_id,
            owner="pallets",
            name="click",
            full_name=BUILTIN_FULL_NAME,
            clone_url=settings.repo_url,
            visibility="public",
            source="builtin",
            added_by=user_id,
        )
        db.add(repo)
    repo.status = "ready"
    repo.default_branch = "main"
    repo.storage_path = ""  # the factory keeps its own clone in .work/; the SaaS does not touch it
    db.flush()

    analysis = _read(settings.output_dir / "repository_analysis.json") or {}
    baseline = analysis.get("baseline", {})
    commit = db.scalar(
        select(RepositoryCommit).where(
            RepositoryCommit.repository_id == repo.id, RepositoryCommit.sha == settings.baseline_commit
        )
    )
    if commit is None:
        commit = RepositoryCommit(repository_id=repo.id, sha=settings.baseline_commit)
        db.add(commit)
    commit.pinned = True
    commit.subject = (baseline.get("subject") or "")[:300]
    commit.author = (baseline.get("author") or "")[:200]

    tasks: dict[str, CodingTask] = {}
    for spec_path in sorted(settings.task_sources.glob("*/spec.json")):
        spec = _read(spec_path)
        slug = spec_path.parent.name
        quality = _read(settings.output_dir / "quality" / f"{slug}.json") or {}
        task = db.scalar(select(CodingTask).where(CodingTask.repository_id == repo.id, CodingTask.slug == slug))
        if task is None:
            task = CodingTask(workspace_id=workspace_id, repository_id=repo.id, slug=slug, title=spec.get("title", slug))
            db.add(task)
        task.title = spec.get("title", slug)[:200]
        task.category = (spec.get("category") or "feature")[:32]
        task.source = "factory"
        task.starting_commit = settings.baseline_commit
        task.quality_score = quality.get("score")
        task.quality_accepted = quality.get("accepted")
        package = settings.packages_dir / slug
        task.package_path = _rel(settings, package) if package.is_dir() else ""
        task.spec = {
            k: spec.get(k)
            for k in ("problem", "proposed_behavior", "acceptance_criteria", "test_scenarios", "relevant_modules",
                      "difficulty", "origin", "expected_files")
        }
        task.spec["blocking_failures"] = quality.get("blocking_failures", [])
        task.status = "quality_rejected" if quality.get("accepted") is False else "quality_accepted"
        tasks[slug] = task
    db.flush()

    runs_imported, results_imported = [], 0
    for summary_path in sorted(settings.validation_dir.glob("*/validation_summary.json")):
        summary = _read(summary_path) or {}
        run_key = summary.get("run_id") or summary_path.parent.name
        run = db.scalar(select(ValidationRun).where(ValidationRun.repository_id == repo.id, ValidationRun.run_key == run_key))
        if run is None:
            run = ValidationRun(workspace_id=workspace_id, repository_id=repo.id, run_key=run_key)
            db.add(run)
        run.engine = "harbor"
        run.engine_version = summary.get("harbor_version", "")
        run.generated_at = summary.get("generated_at", "")
        run.evidence_path = _rel(settings, summary_path.parent)
        run.all_valid = summary.get("all_valid")
        db.flush()
        for slug, entry in (summary.get("tasks") or {}).items():
            task = tasks.get(slug)
            if task is None:
                continue
            res = db.scalar(select(ValidationResult).where(ValidationResult.run_id == run.id, ValidationResult.task_id == task.id))
            if res is None:
                res = ValidationResult(run_id=run.id, task_id=task.id)
                db.add(res)
            nop, oracle = entry.get("nop") or {}, entry.get("oracle") or {}
            res.lint_passed = (entry.get("lint") or {}).get("passed")
            res.nop_reward = nop.get("reward")
            res.oracle_reward = oracle.get("reward")
            res.valid = entry.get("valid")
            reg = entry.get("regression")
            res.regression_no_new_failures = reg.get("no_new_failures") if isinstance(reg, dict) else reg
            res.details = {
                "nop_outcome": nop.get("outcome"),
                "oracle_outcome": oracle.get("outcome"),
                "nop_trial": _rel(settings, Path(nop["trial_dir"])) if nop.get("trial_dir") else None,
                "oracle_trial": _rel(settings, Path(oracle["trial_dir"])) if oracle.get("trial_dir") else None,
            }
            results_imported += 1
            if res.valid and task.status == "quality_accepted":
                task.status = "validated"
        runs_imported.append(run_key)
    db.flush()
    return {
        "repository_id": repo.id,
        "tasks": len(tasks),
        "validation_runs": runs_imported,
        "validation_results": results_imported,
        "note": "pre-audit single-agent runs (validation/manpage-*, evidence/) are not imported; "
        "they remain visible in the factory dashboard history",
    }
