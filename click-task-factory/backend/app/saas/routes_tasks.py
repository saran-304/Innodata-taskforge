"""/api/v1: coding tasks and validation runs stored in the database."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import CodingTask, ConnectedRepository, User, ValidationResult, ValidationRun

router = APIRouter(prefix="/api/v1", tags=["tasks"])


def task_payload(t: CodingTask, repo: ConnectedRepository | None = None) -> dict:
    return {
        "id": t.id,
        "repository_id": t.repository_id,
        "repository": repo.full_name if repo else None,
        "slug": t.slug,
        "title": t.title,
        "category": t.category,
        "status": t.status,
        "source": t.source,
        "starting_commit": t.starting_commit,
        "quality_score": t.quality_score,
        "quality_accepted": t.quality_accepted,
        "package_path": t.package_path,
        "spec": t.spec,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


@router.post("/workspaces/{workspace_id}/factory/import")
def import_factory(workspace_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Register the built-in Click factory's tasks and Harbor runs in this workspace (read-only)."""
    from app.saas.app_setup import STATE
    from app.saas.factory_import import import_factory as do_import

    require_role(db, user, workspace_id, "admin")
    result = do_import(db, workspace_id, STATE["settings"], user.id)
    audit(db, request, "factory.imported", user=user, workspace_id=workspace_id, target_type="repository",
          target_id=result["repository_id"], details={k: result[k] for k in ("tasks", "validation_runs")})
    db.commit()
    return result


@router.get("/workspaces/{workspace_id}/tasks")
def list_tasks(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.execute(
        select(CodingTask, ConnectedRepository)
        .join(ConnectedRepository, ConnectedRepository.id == CodingTask.repository_id)
        .where(CodingTask.workspace_id == workspace_id)
        .order_by(CodingTask.repository_id, CodingTask.slug)
    ).all()
    return [task_payload(t, r) for t, r in rows]


@router.get("/tasks/{task_id}")
def get_task(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    task = db.get(CodingTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    require_role(db, user, task.workspace_id)
    results = db.execute(
        select(ValidationResult, ValidationRun)
        .join(ValidationRun, ValidationRun.id == ValidationResult.run_id)
        .where(ValidationResult.task_id == task.id)
        .order_by(ValidationRun.generated_at.desc(), ValidationRun.id.desc())
    ).all()
    out = task_payload(task, db.get(ConnectedRepository, task.repository_id))
    out["validations"] = [
        {"run": run.run_key, "engine": run.engine, "engine_version": run.engine_version, "generated_at": run.generated_at,
         "lint_passed": r.lint_passed, "nop_reward": r.nop_reward, "oracle_reward": r.oracle_reward, "valid": r.valid,
         "regression_no_new_failures": r.regression_no_new_failures, "details": r.details}
        for r, run in results
    ]
    return out


@router.get("/workspaces/{workspace_id}/validation-runs")
def list_runs(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    runs = db.execute(
        select(ValidationRun, ConnectedRepository)
        .join(ConnectedRepository, ConnectedRepository.id == ValidationRun.repository_id)
        .where(ValidationRun.workspace_id == workspace_id)
        .order_by(ValidationRun.generated_at.desc(), ValidationRun.id.desc())
    ).all()
    out = []
    for run, repo in runs:
        results = db.execute(
            select(ValidationResult, CodingTask.slug, CodingTask.id)
            .join(CodingTask, CodingTask.id == ValidationResult.task_id)
            .where(ValidationResult.run_id == run.id)
            .order_by(CodingTask.slug)
        ).all()
        out.append({
            "id": run.id, "run": run.run_key, "repository": repo.full_name, "engine": run.engine,
            "engine_version": run.engine_version, "generated_at": run.generated_at, "all_valid": run.all_valid,
            "evidence_path": run.evidence_path,
            "results": [
                {"task": slug, "task_id": task_id, "lint_passed": r.lint_passed, "nop_reward": r.nop_reward, "oracle_reward": r.oracle_reward,
                 "valid": r.valid, "regression_no_new_failures": r.regression_no_new_failures, "details": r.details}
                for r, slug, task_id in results
            ],
        })
    return out
