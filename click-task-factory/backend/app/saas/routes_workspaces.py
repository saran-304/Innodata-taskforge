"""/api/v1/workspaces: workspaces, members, dashboard, audit log, jobs, usage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user, workspace_or_404
from app.saas.jobs import enqueue
from app.saas.models import (
    ROLES,
    AuditLog,
    CodingTask,
    ConnectedRepository,
    Job,
    RepositoryIndex,
    UsageRecord,
    User,
    ValidationResult,
    ValidationRun,
    WorkspaceMember,
)
from app.saas.routes_auth import create_workspace

router = APIRouter(prefix="/api/v1", tags=["workspaces"])


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class MemberIn(BaseModel):
    email: str = Field(max_length=320)
    role: str = Field(default="member")


class RoleIn(BaseModel):
    role: str


def job_payload(job: Job, with_log: bool = False) -> dict:
    out = {
        "id": job.id,
        "kind": job.kind,
        "params": job.params,
        "status": job.status,
        "attempts": job.attempts,
        "error": job.error,
        "result": job.result,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
    if with_log:
        out["log"] = job.log
    return out


@router.get("/workspaces")
def list_workspaces(user: User = Depends(require_user), db: Session = Depends(get_db)):
    from app.saas.routes_auth import user_payload

    return user_payload(db, user)["workspaces"]


@router.post("/workspaces")
def new_workspace(body: WorkspaceIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    ws = create_workspace(db, user, body.name)
    audit(db, request, "workspace.created", user=user, workspace_id=ws.id, target_type="workspace", target_id=ws.id)
    db.commit()
    return {"id": ws.id, "name": ws.name, "slug": ws.slug, "role": "owner", "plan": ws.plan}


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    me = require_role(db, user, workspace_id)
    ws = workspace_or_404(db, workspace_id)
    members = db.execute(
        select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id
        )
    ).all()
    return {
        "id": ws.id,
        "name": ws.name,
        "slug": ws.slug,
        "plan": ws.plan,
        "my_role": me.role,
        "members": [
            {"user_id": u.id, "email": u.email, "display_name": u.display_name, "role": m.role} for m, u in members
        ],
    }


@router.post("/workspaces/{workspace_id}/members")
def add_member(workspace_id: int, body: MemberIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    me = require_role(db, user, workspace_id, "admin")
    if body.role not in ROLES:
        raise HTTPException(status_code=422, detail=f"role must be one of {ROLES}")
    if body.role == "owner" and me.role != "owner":
        raise HTTPException(status_code=403, detail="only an owner can add another owner")
    target = db.scalar(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    if target is None:
        # Invitations by e-mail are not implemented; the person must sign up first.
        raise HTTPException(status_code=404, detail="no account with that e-mail; ask them to sign up first")
    if db.scalar(
        select(WorkspaceMember.id).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == target.id)
    ):
        raise HTTPException(status_code=409, detail="already a member")
    db.add(WorkspaceMember(workspace_id=workspace_id, user_id=target.id, role=body.role))
    audit(db, request, "member.added", user=user, workspace_id=workspace_id, target_type="user", target_id=target.id, details={"role": body.role})
    db.commit()
    return {"added": target.id, "role": body.role}


def _owner_count(db: Session, workspace_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner"
        )
    )


@router.patch("/workspaces/{workspace_id}/members/{user_id}")
def change_role(workspace_id: int, user_id: int, body: RoleIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    me = require_role(db, user, workspace_id, "admin")
    if body.role not in ROLES:
        raise HTTPException(status_code=422, detail=f"role must be one of {ROLES}")
    m = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))
    if m is None:
        raise HTTPException(status_code=404, detail="member not found")
    if (m.role == "owner" or body.role == "owner") and me.role != "owner":
        raise HTTPException(status_code=403, detail="only an owner can grant or remove the owner role")
    if m.role == "owner" and body.role != "owner" and _owner_count(db, workspace_id) == 1:
        raise HTTPException(status_code=409, detail="a workspace needs at least one owner")
    old, m.role = m.role, body.role
    audit(db, request, "member.role_changed", user=user, workspace_id=workspace_id, target_type="user", target_id=user_id, details={"from": old, "to": body.role})
    db.commit()
    return {"user_id": user_id, "role": body.role}


@router.delete("/workspaces/{workspace_id}/members/{user_id}")
def remove_member(workspace_id: int, user_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    me = require_role(db, user, workspace_id, "member" if user_id == user.id else "admin")
    m = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))
    if m is None:
        raise HTTPException(status_code=404, detail="member not found")
    if m.role == "owner" and me.role != "owner":
        raise HTTPException(status_code=403, detail="only an owner can remove an owner")
    if m.role == "owner" and _owner_count(db, workspace_id) == 1:
        raise HTTPException(status_code=409, detail="a workspace needs at least one owner")
    db.delete(m)
    audit(db, request, "member.removed", user=user, workspace_id=workspace_id, target_type="user", target_id=user_id)
    db.commit()
    return {"removed": user_id}


@router.get("/workspaces/{workspace_id}/dashboard")
def dashboard(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Every number here is a COUNT over this workspace's rows."""
    require_role(db, user, workspace_id)

    def count(model, *where):
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    repo_ids = select(ConnectedRepository.id).where(ConnectedRepository.workspace_id == workspace_id)
    results = (
        select(ValidationResult)
        .join(ValidationRun, ValidationRun.id == ValidationResult.run_id)
        .where(ValidationRun.workspace_id == workspace_id)
        .subquery()
    )
    validated_tasks = db.scalar(
        select(func.count(func.distinct(results.c.task_id))).where(results.c.valid.is_(True))
    ) or 0
    failed_validations = db.scalar(select(func.count()).select_from(results).where(results.c.valid.is_(False))) or 0
    recent = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(AuditLog.workspace_id == workspace_id)
        .order_by(AuditLog.created_at.desc())
        .limit(12)
    ).all()
    jobs = db.scalars(select(Job).where(Job.workspace_id == workspace_id).order_by(Job.created_at.desc()).limit(8)).all()
    usage = db.execute(
        select(UsageRecord.kind, func.sum(UsageRecord.quantity)).where(UsageRecord.workspace_id == workspace_id).group_by(UsageRecord.kind)
    ).all()
    return {
        "metrics": {
            "repositories": count(ConnectedRepository, ConnectedRepository.workspace_id == workspace_id),
            "repositories_analysed": db.scalar(
                select(func.count(func.distinct(RepositoryIndex.repository_id))).where(
                    RepositoryIndex.repository_id.in_(repo_ids), RepositoryIndex.status == "ready"
                )
            ) or 0,
            "tasks": count(CodingTask, CodingTask.workspace_id == workspace_id),
            "tasks_quality_accepted": count(CodingTask, CodingTask.workspace_id == workspace_id, CodingTask.quality_accepted.is_(True)),
            "validated_tasks": validated_tasks,
            "failed_validations": failed_validations,
            "validation_runs": count(ValidationRun, ValidationRun.workspace_id == workspace_id),
            "jobs_running": count(Job, Job.workspace_id == workspace_id, Job.status.in_(("queued", "running"))),
        },
        "benchmarks": {"available": False, "reason": "model benchmarking is not implemented yet (planned, Phase 5)"},
        "recent_activity": [
            {
                "action": a.action,
                "by": email,
                "target_type": a.target_type,
                "target_id": a.target_id,
                "details": a.details,
                "at": a.created_at.isoformat(),
            }
            for a, email in recent
        ],
        "recent_jobs": [job_payload(j) for j in jobs],
        "usage": {kind: qty for kind, qty in usage},
    }


@router.get("/workspaces/{workspace_id}/audit")
def audit_log(workspace_id: int, limit: int = 100, offset: int = 0, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "admin")
    limit = max(1, min(limit, 500))
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(AuditLog.workspace_id == workspace_id)
        .order_by(AuditLog.created_at.desc())
        .offset(max(0, offset))
        .limit(limit)
    ).all()
    return [
        {"id": a.id, "action": a.action, "by": email, "target_type": a.target_type, "target_id": a.target_id,
         "details": a.details, "ip": a.ip, "at": a.created_at.isoformat()}
        for a, email in rows
    ]


@router.get("/workspaces/{workspace_id}/jobs")
def list_jobs(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(Job).where(Job.workspace_id == workspace_id).order_by(Job.created_at.desc()).limit(100)).all()
    return [job_payload(j) for j in rows]


def _job_for(db: Session, user: User, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.workspace_id is None:
        raise HTTPException(status_code=404, detail="job not found")
    require_role(db, user, job.workspace_id)
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return job_payload(_job_for(db, user, job_id), with_log=True)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    job = _job_for(db, user, job_id)
    if job.status not in ("failed", "interrupted"):
        raise HTTPException(status_code=409, detail=f"only failed or interrupted jobs can be retried (status: {job.status})")
    new = enqueue(db, job.kind, {**job.params, "retry_of": job.id}, workspace_id=job.workspace_id, user_id=user.id)
    audit(db, request, "job.retried", user=user, workspace_id=job.workspace_id, target_type="job", target_id=job.id, details={"new_job": new.id})
    db.commit()
    return job_payload(new)


@router.get("/workspaces/{workspace_id}/usage")
def usage(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    from app.saas.limits import limits_for

    require_role(db, user, workspace_id)
    ws = workspace_or_404(db, workspace_id)
    rows = db.execute(
        select(UsageRecord.kind, func.sum(UsageRecord.quantity), func.count()).where(UsageRecord.workspace_id == workspace_id).group_by(UsageRecord.kind)
    ).all()
    return {
        "plan": ws.plan,
        "limits": limits_for(ws.plan),
        "repositories": db.scalar(select(func.count()).select_from(ConnectedRepository).where(ConnectedRepository.workspace_id == workspace_id)),
        "usage": [{"kind": k, "quantity": q, "events": n} for k, q, n in rows],
        "billing": "not implemented: plans are planned tiers only, no payment processing",
    }
