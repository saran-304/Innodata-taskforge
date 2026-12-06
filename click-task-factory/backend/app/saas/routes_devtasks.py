"""/api/v1: development tasks (Developer Workspace task manager).

* Statuses follow the brief. ``ai_running`` is reserved for the agent runtime and cannot be set
  through this API; ``test_status`` is read-only here (only a test runner may record results).
* Related files must exist in the repository's index at the task's starting commit.
* Every change is recorded as a task event (activity history) and in the workspace audit log.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.saas import gitsafe
from app.saas.db import get_db
from app.saas.deps import audit, membership, require_role, require_user
from app.saas.models import (
    DEV_PRIORITIES,
    DEV_STATUSES,
    ConnectedRepository,
    DevTask,
    DevTaskEvent,
    RepositoryCommit,
    RepositoryFile,
    RepositoryIndex,
    User,
)

router = APIRouter(prefix="/api/v1", tags=["dev-tasks"])
RESERVED_STATUSES = {"ai_running"}


class TaskIn(BaseModel):
    repository_id: int
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=20000)
    priority: str = "medium"
    labels: list[str] = Field(default_factory=list, max_length=20)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=50)
    related_files: list[str] = Field(default_factory=list, max_length=100)
    starting_commit: str = Field(default="", max_length=200)
    assignee_user_id: int | None = None


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=20000)
    status: str | None = None
    priority: str | None = None
    labels: list[str] | None = Field(default=None, max_length=20)
    acceptance_criteria: list[str] | None = Field(default=None, max_length=50)
    related_files: list[str] | None = Field(default=None, max_length=100)
    assignee_user_id: int | None = None
    unassign: bool = False


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


def _criteria(items: list[str]) -> list[dict]:
    out = []
    for text in items:
        text = text.strip()
        if not text:
            continue
        if len(text) > 500:
            raise HTTPException(status_code=422, detail="each acceptance criterion must be at most 500 characters")
        out.append({"id": f"AC-{len(out) + 1}", "text": text})
    return out


def _labels(items: list[str]) -> list[str]:
    seen = []
    for label in items:
        label = label.strip().lower()[:40]
        if label and label not in seen:
            seen.append(label)
    return seen


def _index_for(db: Session, repo: ConnectedRepository, sha: str) -> RepositoryIndex | None:
    return db.scalar(select(RepositoryIndex).join(RepositoryCommit, RepositoryCommit.id == RepositoryIndex.commit_id)
                     .where(RepositoryIndex.repository_id == repo.id, RepositoryCommit.sha == sha, RepositoryIndex.status == "ready"))


def _files(db: Session, repo: ConnectedRepository, sha: str, paths: list[str]) -> list[str]:
    paths = list(dict.fromkeys(p.strip().lstrip("/") for p in paths if p.strip()))
    if not paths:
        return []
    idx = _index_for(db, repo, sha) if sha else None
    if idx is None:
        raise HTTPException(status_code=422, detail="related files can only be set once the starting commit is indexed")
    known = set(db.scalars(select(RepositoryFile.path).where(RepositoryFile.index_id == idx.id, RepositoryFile.path.in_(paths))))
    missing = [p for p in paths if p not in known]
    if missing:
        raise HTTPException(status_code=422, detail=f"not in the repository at {sha[:12]}: {', '.join(missing[:5])}")
    return paths


def _starting_commit(db: Session, repo: ConnectedRepository, ref: str) -> str:
    ref = ref.strip()
    if ref:
        if repo.storage_path and repo.status == "ready":
            try:
                return gitsafe.resolve_commit(gitsafe.Path(repo.storage_path), ref)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
        sha = db.scalar(select(RepositoryCommit.sha).where(RepositoryCommit.repository_id == repo.id,
                                                           RepositoryCommit.sha.startswith(ref.lower())))
        if not sha:
            raise HTTPException(status_code=422, detail="unknown commit for this repository")
        return sha
    # default: the most recently indexed commit, else the most recently recorded one
    row = db.execute(select(RepositoryCommit.sha).join(RepositoryIndex, RepositoryIndex.commit_id == RepositoryCommit.id)
                     .where(RepositoryCommit.repository_id == repo.id, RepositoryIndex.status == "ready")
                     .order_by(RepositoryIndex.finished_at.desc())).first()
    if row:
        return row[0]
    return db.scalar(select(RepositoryCommit.sha).where(RepositoryCommit.repository_id == repo.id)
                     .order_by(RepositoryCommit.created_at.desc())) or ""


def _assignee(db: Session, workspace_id: int, user_id: int | None) -> int | None:
    if user_id is None:
        return None
    target = db.get(User, user_id)
    if target is None or membership(db, target, workspace_id) is None:
        raise HTTPException(status_code=422, detail="the assignee must be a member of this workspace")
    return user_id


def task_payload(db: Session, t: DevTask, with_events: bool = False) -> dict:
    repo = db.get(ConnectedRepository, t.repository_id)
    assignee = db.get(User, t.assignee_user_id) if t.assignee_user_id else None
    out = {
        "id": t.id, "key": f"DF-{t.number}", "number": t.number, "workspace_id": t.workspace_id,
        "repository_id": t.repository_id, "repository": repo.full_name if repo else None,
        "title": t.title, "description": t.description, "starting_commit": t.starting_commit,
        "status": t.status, "priority": t.priority, "labels": t.labels, "acceptance_criteria": t.acceptance_criteria,
        "related_files": t.related_files, "assignee": {"id": assignee.id, "name": assignee.display_name} if assignee else None,
        "assignee_agent": t.assignee_agent or None, "test_status": t.test_status, "source": t.source,
        "created_at": t.created_at.isoformat(), "updated_at": t.updated_at.isoformat(),
    }
    if with_events:
        rows = db.execute(select(DevTaskEvent, User.display_name).outerjoin(User, User.id == DevTaskEvent.user_id)
                          .where(DevTaskEvent.task_id == t.id).order_by(DevTaskEvent.id)).all()
        out["events"] = [{"kind": e.kind, "by": name, "details": e.details, "at": e.created_at.isoformat()} for e, name in rows]
    return out


def _task(db: Session, user: User, task_id: int) -> DevTask:
    t = db.get(DevTask, task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    require_role(db, user, t.workspace_id)
    return t


@router.get("/workspaces/{workspace_id}/dev-tasks")
def list_tasks(workspace_id: int, status: str = "", repository_id: int | None = None, q: str = "",
               user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    query = select(DevTask).where(DevTask.workspace_id == workspace_id)
    if status:
        query = query.where(DevTask.status.in_(status.split(",")))
    if repository_id:
        query = query.where(DevTask.repository_id == repository_id)
    if q.strip():
        query = query.where(DevTask.title.ilike(f"%{q.strip()}%", escape="\\"))
    rows = db.scalars(query.order_by(DevTask.number.desc()).limit(500)).all()
    return {"statuses": list(DEV_STATUSES), "priorities": list(DEV_PRIORITIES), "reserved_statuses": sorted(RESERVED_STATUSES),
            "tasks": [task_payload(db, t) for t in rows]}


@router.post("/workspaces/{workspace_id}/dev-tasks")
def create_task(workspace_id: int, body: TaskIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "member")
    repo = db.get(ConnectedRepository, body.repository_id)
    if repo is None or repo.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="repository not found in this workspace")
    if body.priority not in DEV_PRIORITIES:
        raise HTTPException(status_code=422, detail=f"priority must be one of {DEV_PRIORITIES}")
    sha = _starting_commit(db, repo, body.starting_commit)
    files = _files(db, repo, sha, body.related_files)
    for _attempt in range(3):
        number = (db.scalar(select(func.max(DevTask.number)).where(DevTask.workspace_id == workspace_id)) or 0) + 1
        t = DevTask(workspace_id=workspace_id, repository_id=repo.id, number=number, title=body.title.strip(),
                    description=body.description, starting_commit=sha, priority=body.priority, labels=_labels(body.labels),
                    acceptance_criteria=_criteria(body.acceptance_criteria), related_files=files,
                    assignee_user_id=_assignee(db, workspace_id, body.assignee_user_id), created_by=user.id, source="manual")
        db.add(t)
        try:
            db.flush()
            break
        except IntegrityError:  # two tasks created at once got the same number
            db.rollback()
    else:
        raise HTTPException(status_code=409, detail="could not allocate a task number; retry")
    db.add(DevTaskEvent(task_id=t.id, user_id=user.id, kind="created", details={"status": t.status, "starting_commit": sha}))
    audit(db, request, "dev_task.created", user=user, workspace_id=workspace_id, target_type="dev_task", target_id=t.id,
          details={"key": f"DF-{t.number}"})
    db.commit()
    return task_payload(db, t, with_events=True)


@router.get("/dev-tasks/{task_id}")
def get_task(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return task_payload(db, _task(db, user, task_id), with_events=True)


@router.patch("/dev-tasks/{task_id}")
def update_task(task_id: int, body: TaskPatch, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id)
    repo = db.get(ConnectedRepository, t.repository_id)
    changes: dict = {}
    if body.status is not None and body.status != t.status:
        if body.status not in DEV_STATUSES:
            raise HTTPException(status_code=422, detail=f"status must be one of {DEV_STATUSES}")
        if body.status in RESERVED_STATUSES or t.status in RESERVED_STATUSES:
            raise HTTPException(status_code=409, detail="'ai_running' is set only by the agent runtime")
        changes["status"] = [t.status, body.status]
        t.status = body.status
    if body.priority is not None and body.priority != t.priority:
        if body.priority not in DEV_PRIORITIES:
            raise HTTPException(status_code=422, detail=f"priority must be one of {DEV_PRIORITIES}")
        changes["priority"] = [t.priority, body.priority]
        t.priority = body.priority
    if body.title is not None and body.title.strip() != t.title:
        changes["title"] = [t.title, body.title.strip()]
        t.title = body.title.strip()
    if body.description is not None and body.description != t.description:
        changes["description"] = "edited"
        t.description = body.description
    if body.labels is not None:
        labels = _labels(body.labels)
        if labels != t.labels:
            changes["labels"] = [t.labels, labels]
            t.labels = labels
    if body.acceptance_criteria is not None:
        crit = _criteria(body.acceptance_criteria)
        if crit != t.acceptance_criteria:
            changes["acceptance_criteria"] = f"{len(t.acceptance_criteria)} -> {len(crit)} criteria"
            t.acceptance_criteria = crit
    if body.related_files is not None:
        files = _files(db, repo, t.starting_commit, body.related_files)
        if files != t.related_files:
            changes["related_files"] = [t.related_files, files]
            t.related_files = files
    if body.unassign and t.assignee_user_id is not None:
        changes["assignee"] = [t.assignee_user_id, None]
        t.assignee_user_id = None
    elif body.assignee_user_id is not None and body.assignee_user_id != t.assignee_user_id:
        changes["assignee"] = [t.assignee_user_id, _assignee(db, t.workspace_id, body.assignee_user_id)]
        t.assignee_user_id = body.assignee_user_id
    if not changes:
        return task_payload(db, t, with_events=True)
    kind = "status_changed" if list(changes) == ["status"] else "updated"
    db.add(DevTaskEvent(task_id=t.id, user_id=user.id, kind=kind, details=changes))
    audit(db, request, f"dev_task.{kind}", user=user, workspace_id=t.workspace_id, target_type="dev_task", target_id=t.id,
          details={"fields": sorted(changes)})
    db.commit()
    return task_payload(db, t, with_events=True)


@router.post("/dev-tasks/{task_id}/comments")
def comment(task_id: int, body: CommentIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id)
    db.add(DevTaskEvent(task_id=t.id, user_id=user.id, kind="comment", details={"text": body.text}))
    db.commit()
    return task_payload(db, t, with_events=True)
