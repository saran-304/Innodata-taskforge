"""/api/v1: approvals for remote write actions, and the gate every GitHub write must pass.

Permission levels (brief §7): 1 read, 2 local workspace, 3 GitHub branch (create_branch, push),
4 pull request (open_pr, update_pr), 5 merge. Levels 1–2 need workspace membership only.
Levels 3–5 need an explicit approval record made by a signed-in person (agents have no session
and cannot approve), bound to one repository, action, target branch and change hash, with an
expiry. ``require_approval`` re-checks everything at execution time, including the GitHub App's
installed permissions, and never allows a write to the repository's default branch.

GitHub write operations themselves are not implemented yet; this gate is what they will call.
"""

from __future__ import annotations

import re
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas import gitsafe
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import APPROVAL_ACTIONS, Approval, ConnectedRepository, DevTask, GithubInstallation, User, utcnow

router = APIRouter(prefix="/api/v1", tags=["approvals"])
HASH_RE = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")
MAX_TTL_MIN = 24 * 60


class ApprovalIn(BaseModel):
    action: str
    target_branch: str = Field(min_length=1, max_length=200)
    subject_hash: str = Field(min_length=40, max_length=64)  # commit SHA or SHA-256 of the patch
    scope: str = "once"
    dev_task_id: int | None = None
    ttl_minutes: int = Field(default=60, ge=1, le=MAX_TTL_MIN)


class ApprovalDenied(HTTPException):
    def __init__(self, reason: str):
        super().__init__(status_code=403, detail=f"not approved: {reason}")


def approval_payload(a: Approval) -> dict:
    return {"id": a.id, "repository_id": a.repository_id, "dev_task_id": a.dev_task_id, "user_id": a.user_id,
            "action": a.action, "level": a.level, "target_branch": a.target_branch, "subject_hash": a.subject_hash,
            "scope": a.scope, "status": a.status, "expires_at": a.expires_at.isoformat(), "created_at": a.created_at.isoformat(),
            "used_at": a.used_at.isoformat() if a.used_at else None, "revoked_at": a.revoked_at.isoformat() if a.revoked_at else None,
            "reversible": a.action not in ("merge",)}


def _aware(dt):
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def _check_target(repo: ConnectedRepository, action: str, branch: str) -> None:
    if action not in APPROVAL_ACTIONS:
        raise HTTPException(status_code=422, detail=f"action must be one of {sorted(APPROVAL_ACTIONS)}")
    if not gitsafe.REF_RE.match(branch) or branch.startswith("refs/"):
        raise HTTPException(status_code=422, detail="invalid branch name")
    if action in ("create_branch", "push") and branch == (repo.default_branch or "main"):
        raise ApprovalDenied(f"DEVFACTORY never writes directly to the default branch '{branch}'")


def installed_permission_ok(db: Session, repo: ConnectedRepository, action: str) -> tuple[bool, str]:
    """Approvals never exceed what the GitHub App installation actually grants."""
    if not repo.installation_id:
        return False, "the repository was not imported through a GitHub App installation with write access"
    inst = db.get(GithubInstallation, repo.installation_id)
    if inst is None or inst.status != "active":
        return False, "the GitHub App installation is not active"
    p = inst.permissions or {}
    need = {"create_branch": ("contents", "write"), "push": ("contents", "write"), "open_pr": ("pull_requests", "write"),
            "update_pr": ("pull_requests", "write"), "merge": ("contents", "write")}[action]
    if p.get(need[0]) != need[1]:
        return False, f"the installation grants {need[0]}={p.get(need[0], 'none')}, {need[1]} is required"
    return True, ""


def require_approval(db: Session, *, user: User, repo: ConnectedRepository, action: str, target_branch: str,
                     subject_hash: str, consume: bool = True) -> Approval:
    """The execution-time gate. Raises ApprovalDenied unless a valid matching approval exists."""
    _check_target(repo, action, target_branch)
    member = require_role(db, user, repo.workspace_id, "admin" if APPROVAL_ACTIONS[action] >= 5 else "member")
    ok, why = installed_permission_ok(db, repo, action)
    if not ok:
        raise ApprovalDenied(why)
    rows = db.scalars(select(Approval).where(
        Approval.repository_id == repo.id, Approval.action == action, Approval.target_branch == target_branch,
        Approval.subject_hash == subject_hash.lower(), Approval.status == "granted").order_by(Approval.id.desc())).all()
    now = utcnow()
    for a in rows:
        if _aware(a.expires_at) <= now:
            continue
        if a.level >= 5 and a.user_id == user.id and member.role != "owner":
            continue  # merge approvals by a non-owner must come from someone else
        if consume and a.scope == "once":
            a.status, a.used_at = "used", now
        db.flush()
        return a
    raise ApprovalDenied(f"no valid approval for {action} of {subject_hash[:12]} to '{target_branch}'")


@router.post("/repositories/{repo_id}/approvals")
def grant(repo_id: int, body: ApprovalIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = db.get(ConnectedRepository, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="repository not found")
    level = APPROVAL_ACTIONS.get(body.action)
    require_role(db, user, repo.workspace_id, "admin" if (level or 0) >= 5 else "member")
    _check_target(repo, body.action, body.target_branch)
    if not HASH_RE.match(body.subject_hash.lower()):
        raise HTTPException(status_code=422, detail="subject_hash must be a 40-character commit SHA or a 64-character SHA-256")
    if body.scope not in ("once", "task"):
        raise HTTPException(status_code=422, detail="scope must be 'once' or 'task'")
    if body.scope == "task" or body.dev_task_id is not None:
        task = db.get(DevTask, body.dev_task_id) if body.dev_task_id else None
        if task is None or task.repository_id != repo.id:
            raise HTTPException(status_code=422, detail="scope 'task' needs a development task of this repository")
    a = Approval(workspace_id=repo.workspace_id, repository_id=repo.id, user_id=user.id, dev_task_id=body.dev_task_id,
                 action=body.action, level=level, target_branch=body.target_branch, subject_hash=body.subject_hash.lower(),
                 scope=body.scope, status="granted", expires_at=utcnow() + timedelta(minutes=body.ttl_minutes))
    db.add(a)
    db.flush()
    ok, why = installed_permission_ok(db, repo, body.action)
    audit(db, request, "approval.granted", user=user, workspace_id=repo.workspace_id, target_type="approval", target_id=a.id,
          details={"action": body.action, "branch": body.target_branch, "hash": a.subject_hash, "scope": a.scope,
                   "installation_allows": ok})
    db.commit()
    return {**approval_payload(a), "executable": ok, "blocked_by": why or None}


@router.get("/workspaces/{workspace_id}/approvals")
def list_approvals(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(Approval).where(Approval.workspace_id == workspace_id).order_by(Approval.id.desc()).limit(200)).all()
    now = utcnow()
    out = []
    for a in rows:
        p = approval_payload(a)
        if a.status == "granted" and _aware(a.expires_at) <= now:
            p["status"] = "expired"
        out.append(p)
    return out


@router.post("/approvals/{approval_id}/revoke")
def revoke(approval_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    a = db.get(Approval, approval_id)
    if a is None:
        raise HTTPException(status_code=404, detail="approval not found")
    require_role(db, user, a.workspace_id, "member" if a.user_id == user.id else "admin")
    if a.status != "granted":
        raise HTTPException(status_code=409, detail=f"approval is already {a.status}")
    a.status, a.revoked_at = "revoked", utcnow()
    audit(db, request, "approval.revoked", user=user, workspace_id=a.workspace_id, target_type="approval", target_id=a.id)
    db.commit()
    return approval_payload(a)
