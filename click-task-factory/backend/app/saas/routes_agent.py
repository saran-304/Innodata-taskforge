"""/api/v1: the AI Engineer (agent sessions, stage actions, approvals, activity).

Every model-driven step runs as a background job (one at a time per session). Every decision that
changes what reaches the repository is a person's API call: approving the plan, approving or
rejecting the change, committing, and (through the existing approval gate) pushing and opening a
pull request. The model has no route of its own and cannot call any of these.
"""

from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.saas import agent, gitsafe, jobs, sandbox
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import (
    AgentSession,
    AgentStep,
    ConnectedRepository,
    DevTask,
    DevTaskEvent,
    Job,
    RepositoryCommit,
    RepositoryIndex,
    User,
)
from app.saas.routes_approvals import require_approval

router = APIRouter(prefix="/api/v1", tags=["ai-engineer"])

# stage -> stages from which the action may start
ACTION_STAGES = {
    "analyse": ("new", "analysed", "discovered"),
    "discover": ("analysed", "discovered"),
    "plan": ("analysed", "discovered", "planned"),
    "implement": ("plan_approved", "implemented", "change_rejected"),
}
ACTIVE = ("queued", "running")


class SessionIn(BaseModel):
    repository_id: int
    ref: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=200)


class SelectIn(BaseModel):
    suggestion_id: str | None = Field(default=None, max_length=10)
    request: str | None = Field(default=None, max_length=4000)


class TextIn(BaseModel):
    text: str = Field(default="", max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ChangeApproveIn(BaseModel):
    patch_sha256: str = Field(min_length=64, max_length=64)


def _session(db: Session, user: User, session_id: int) -> AgentSession:
    s = db.get(AgentSession, session_id)
    if s is None or s.purpose != "engineer":  # task-factory sessions have their own routes (routes_factory)
        raise HTTPException(status_code=404, detail="agent session not found")
    require_role(db, user, s.workspace_id, "member")
    return s


def active_job(db: Session, s: AgentSession) -> Job | None:
    rows = db.scalars(select(Job).where(Job.workspace_id == s.workspace_id, Job.kind.like("agent.%"),
                                        Job.status.in_(ACTIVE)).order_by(Job.created_at.desc())).all()
    return next((j for j in rows if int((j.params or {}).get("session_id") or 0) == s.id), None)


def _job_brief(j: Job | None) -> dict | None:
    if j is None:
        return None
    return {"id": j.id, "kind": j.kind, "status": j.status, "error": j.error,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "finished_at": j.finished_at.isoformat() if j.finished_at else None}


def session_payload(db: Session, s: AgentSession, *, full: bool = False) -> dict:
    repo = db.get(ConnectedRepository, s.repository_id)
    task = db.get(DevTask, s.dev_task_id) if s.dev_task_id else None
    out = {"id": s.id, "workspace_id": s.workspace_id, "repository_id": s.repository_id,
           "repository": repo.full_name if repo else None, "default_branch": repo.default_branch if repo else None,
           "title": s.title, "stage": s.stage, "base_commit": s.base_commit, "provider": s.provider, "model": s.model,
           "branch": s.branch, "dev_task": {"id": task.id, "key": f"DF-{task.number}", "status": task.status} if task else None,
           "tokens": {"input": s.tokens_in, "output": s.tokens_out}, "cancel_requested": s.cancel_requested,
           "created_at": s.created_at.isoformat(), "updated_at": s.updated_at.isoformat(),
           "active_job": _job_brief(active_job(db, s))}
    if full:
        change = {k: v for k, v in (s.change or {}).items() if k != "patch"}
        out.update(analysis=s.analysis, suggestions=s.suggestions, selected=s.selected, plan=s.plan, change=change,
                   tests=s.tests, review=s.review)
        steps = db.execute(select(AgentStep, User.display_name).outerjoin(User, User.id == AgentStep.user_id)
                           .where(AgentStep.session_id == s.id).order_by(AgentStep.id.desc()).limit(400)).all()
        out["steps"] = [{"id": st.id, "kind": st.kind, "role": st.role, "content": st.content, "data": st.data,
                         "job_id": st.job_id, "by": name, "at": st.created_at.isoformat()} for st, name in reversed(steps)]
        jobs_ = db.scalars(select(Job).where(Job.workspace_id == s.workspace_id, Job.kind.like("agent.%"))
                           .order_by(Job.created_at.desc()).limit(200)).all()
        out["jobs"] = [_job_brief(j) for j in jobs_ if int((j.params or {}).get("session_id") or 0) == s.id][:30]
    return out


def _step(db: Session, s: AgentSession, user: User, kind: str, content: str, data: dict | None = None,
          job_id: str = "") -> None:
    agent.record(s.id, kind, "user", content, data, job_id=job_id, user_id=user.id, db=db)


# ------------------------------------------------------------------ status and sessions


@router.get("/workspaces/{workspace_id}/agent/status")
def status(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    ok, why = sandbox.status()
    return {"provider": agent.provider_status(db, workspace_id),
            "sandbox": {"available": ok, "detail": why, "image": sandbox.image(), "supports": ["python/pytest"]},
            "git_available": shutil.which("git") is not None}


@router.get("/workspaces/{workspace_id}/agent/sessions")
def list_sessions(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(AgentSession).where(AgentSession.workspace_id == workspace_id,
                                                 AgentSession.purpose == "engineer")
                      .order_by(AgentSession.updated_at.desc()).limit(200)).all()
    return {"sessions": [session_payload(db, s) for s in rows]}


@router.post("/workspaces/{workspace_id}/agent/sessions")
def create_session(workspace_id: int, body: SessionIn, request: Request, user: User = Depends(require_user),
                   db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "member")
    repo = db.get(ConnectedRepository, body.repository_id)
    if repo is None or repo.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="repository not found in this workspace")
    if repo.status != "ready" or not repo.storage_path:
        raise HTTPException(status_code=409, detail=f"repository is not ready (status: {repo.status})")
    try:
        sha = gitsafe.resolve_commit(agent.git_dir_of(repo), body.ref.strip() or repo.default_branch or "HEAD")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    commit = db.scalar(select(RepositoryCommit).where(RepositoryCommit.repository_id == repo.id, RepositoryCommit.sha == sha))
    idx = db.scalar(select(RepositoryIndex).where(RepositoryIndex.commit_id == commit.id)) if commit else None
    if idx is None or idx.status != "ready":
        raise HTTPException(status_code=409, detail=f"commit {sha[:12]} is not indexed yet: index it in Repositories first")
    s = AgentSession(workspace_id=workspace_id, repository_id=repo.id, created_by=user.id, base_commit=sha,
                     title=(body.title.strip() or f"{repo.full_name} @ {sha[:7]}")[:200],
                     model=agent.provider_status(db, workspace_id)["model"])
    db.add(s)
    db.flush()
    _step(db, s, user, "stage", f"session created on {repo.full_name} at {sha[:12]}", {"stage": "new", "commit": sha})
    audit(db, request, "agent.session_created", user=user, workspace_id=workspace_id, target_type="agent_session",
          target_id=s.id, details={"repository": repo.full_name, "commit": sha})
    db.commit()
    return session_payload(db, s, full=True)


@router.get("/agent/sessions/{session_id}")
def get_session(session_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return session_payload(db, _session(db, user, session_id), full=True)


@router.get("/agent/sessions/{session_id}/diff")
def get_diff(session_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    c = s.change or {}
    return {"patch": c.get("patch", ""), "truncated": c.get("patch_truncated", False), "patch_sha256": c.get("patch_sha256"),
            "files": c.get("files", [])}


# ------------------------------------------------------------------ model-driven steps (jobs)


def _enqueue(db: Session, s: AgentSession, user: User, kind: str, params: dict | None = None) -> Job:
    if active_job(db, s) is not None:
        raise HTTPException(status_code=409, detail="this session already has a running step; wait for it or cancel it")
    try:
        agent.resolve_conf(db, s.workspace_id)
    except (agent.AgentError, agent.gemini.GeminiError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    s.cancel_requested = False
    job = jobs.enqueue(db, f"agent.{kind}", {"session_id": s.id, **(params or {})}, workspace_id=s.workspace_id,
                       user_id=user.id)
    return job


@router.post("/agent/sessions/{session_id}/run/{action}")
def run_action(session_id: int, action: str, request: Request, body: TextIn | None = None,
               user: User = Depends(require_user), db: Session = Depends(get_db)):
    if action not in ACTION_STAGES:
        raise HTTPException(status_code=404, detail="unknown action")
    s = _session(db, user, session_id)
    if s.stage not in ACTION_STAGES[action]:
        raise HTTPException(status_code=409, detail=f"'{action}' is not possible at stage '{s.stage}'")
    if action == "plan" and not s.selected:
        raise HTTPException(status_code=409, detail="select a suggestion or describe a request first")
    params = {"feedback": body.text} if action == "implement" and body and body.text.strip() else {}
    job = _enqueue(db, s, user, action, params)
    _step(db, s, user, "message", f"started: {action}" + (f" with feedback: {body.text.strip()}" if params else ""),
          {"action": action}, job_id=job.id)
    audit(db, request, f"agent.{action}", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"job_id": job.id})
    db.commit()
    return {"job_id": job.id, "session": session_payload(db, s)}


@router.post("/agent/sessions/{session_id}/chat")
def chat(session_id: int, body: ChatIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    if s.stage == "closed":
        raise HTTPException(status_code=409, detail="the session is closed")
    job = _enqueue(db, s, user, "chat", {"message": body.message.strip()})
    agent.record(s.id, "message", "user", body.message.strip(), job_id=job.id, user_id=user.id, db=db)
    db.commit()
    return {"job_id": job.id}


@router.post("/agent/sessions/{session_id}/cancel")
def cancel(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    j = active_job(db, s)
    if j is None:
        raise HTTPException(status_code=409, detail="nothing is running in this session")
    s.cancel_requested = True
    db.commit()
    cancelled_now = jobs.cancel_queued(j.id)
    db.refresh(s)
    _step(db, s, user, "stage", "cancellation requested" + (" (job had not started)" if cancelled_now else ""),
          {"job_id": j.id})
    audit(db, request, "agent.cancel", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"job_id": j.id})
    db.commit()
    return {"cancelled": True, "job_id": j.id, "was_queued": cancelled_now}


# ------------------------------------------------------------------ person decisions


def _require_idle(db: Session, s: AgentSession) -> None:
    if active_job(db, s) is not None:
        raise HTTPException(status_code=409, detail="wait for the running step to finish (or cancel it) first")


@router.post("/agent/sessions/{session_id}/select")
def select_item(session_id: int, body: SelectIn, request: Request, user: User = Depends(require_user),
                db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage not in ("analysed", "discovered", "planned"):
        raise HTTPException(status_code=409, detail=f"cannot change the selection at stage '{s.stage}'")
    if body.suggestion_id:
        item = next((x for x in s.suggestions or [] if x.get("id") == body.suggestion_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail="suggestion not found")
        selected = {"source": "suggestion", **item}
    elif body.request and body.request.strip():
        selected = {"source": "user_request", "title": body.request.strip()[:200], "rationale": body.request.strip()}
    else:
        raise HTTPException(status_code=422, detail="give suggestion_id or request")
    s.selected, s.plan = selected, {}
    s.stage = "discovered" if s.suggestions else "analysed"
    _step(db, s, user, "message", f"selected: {selected['title']}", {"selected": selected})
    audit(db, request, "agent.selected", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"title": selected["title"]})
    db.commit()
    return session_payload(db, s, full=True)


def _new_task(db: Session, s: AgentSession, user: User) -> DevTask:
    plan = s.plan or {}
    description = plan.get("summary", "") + "\n\nSubtasks:\n" + "\n".join(f"- {x}" for x in plan.get("subtasks", []))
    criteria = [{"text": c, "done": False} for c in plan.get("acceptance_criteria", [])]
    files = [f["path"] for f in plan.get("files", []) if f.get("action") == "modify"]
    for _attempt in range(3):
        number = (db.scalar(select(func.max(DevTask.number)).where(DevTask.workspace_id == s.workspace_id)) or 0) + 1
        t = DevTask(workspace_id=s.workspace_id, repository_id=s.repository_id, number=number,
                    title=(plan.get("title") or s.title)[:200], description=description[:20000], starting_commit=s.base_commit,
                    status="ready", priority="medium", labels=["ai-engineer"], acceptance_criteria=criteria,
                    related_files=files[:100], assignee_agent="ai-engineer", created_by=user.id, source="ai")
        db.add(t)
        try:
            with db.begin_nested():
                db.flush()
            break
        except IntegrityError:
            db.expunge(t)
    else:
        raise HTTPException(status_code=409, detail="could not allocate a task number; retry")
    db.add(DevTaskEvent(task_id=t.id, user_id=user.id, kind="created",
                        details={"status": t.status, "source": "ai", "agent_session": s.id}))
    return t


@router.post("/agent/sessions/{session_id}/plan/approve")
def approve_plan(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage != "planned" or not s.plan:
        raise HTTPException(status_code=409, detail=f"there is no plan waiting for approval (stage '{s.stage}')")
    if s.dev_task_id is None:
        s.dev_task_id = _new_task(db, s, user).id
    s.stage = "plan_approved"
    _step(db, s, user, "approval", f"plan approved by {user.display_name}", {"decision": "plan_approved",
                                                                            "plan_title": s.plan.get("title")})
    audit(db, request, "agent.plan_approved", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"dev_task_id": s.dev_task_id})
    db.commit()
    return session_payload(db, s, full=True)


@router.post("/agent/sessions/{session_id}/plan/reject")
def reject_plan(session_id: int, body: TextIn, request: Request, user: User = Depends(require_user),
                db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage != "planned":
        raise HTTPException(status_code=409, detail=f"there is no plan waiting for approval (stage '{s.stage}')")
    s.stage = "discovered" if s.suggestions else "analysed"
    if body.text.strip():
        s.selected = {**s.selected, "feedback": body.text.strip()}
    _step(db, s, user, "approval", f"plan rejected by {user.display_name}" + (f": {body.text.strip()}" if body.text.strip() else ""),
          {"decision": "plan_rejected"})
    audit(db, request, "agent.plan_rejected", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id)
    db.commit()
    return session_payload(db, s, full=True)


@router.post("/agent/sessions/{session_id}/change/approve")
def approve_change(session_id: int, body: ChangeApproveIn, request: Request, user: User = Depends(require_user),
                   db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage != "implemented":
        raise HTTPException(status_code=409, detail=f"there is no change waiting for review (stage '{s.stage}')")
    if body.patch_sha256.lower() != (s.change or {}).get("patch_sha256"):
        raise HTTPException(status_code=409, detail="the change has been updated since you loaded it; review it again")
    s.stage = "change_approved"
    tests = ((s.tests or {}).get("after") or {}).get("status", "not_run")
    _step(db, s, user, "approval", f"change approved by {user.display_name} (server tests: {tests})",
          {"decision": "change_approved", "patch_sha256": body.patch_sha256, "tests": tests})
    agent._task_event(db, s, "ai_change_approved", {"patch_sha256": body.patch_sha256}, user_id=user.id)
    audit(db, request, "agent.change_approved", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"patch_sha256": body.patch_sha256, "tests": tests})
    db.commit()
    return session_payload(db, s, full=True)


@router.post("/agent/sessions/{session_id}/change/reject")
def reject_change(session_id: int, body: TextIn, request: Request, user: User = Depends(require_user),
                  db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage not in ("implemented", "change_approved"):
        raise HTTPException(status_code=409, detail=f"there is no change to reject (stage '{s.stage}')")
    s.stage = "change_rejected"
    _step(db, s, user, "approval", f"change rejected by {user.display_name}" + (f": {body.text.strip()}" if body.text.strip() else ""),
          {"decision": "change_rejected", "feedback": body.text.strip()})
    agent._task_event(db, s, "ai_change_rejected", {"feedback": body.text.strip()[:500]}, user_id=user.id, status="in_progress")
    audit(db, request, "agent.change_rejected", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id)
    db.commit()
    return session_payload(db, s, full=True)


@router.post("/agent/sessions/{session_id}/commit")
def commit(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    if s.stage != "change_approved":
        raise HTTPException(status_code=409, detail="approve the change before committing it")
    try:
        result = agent.commit_change(db, s, user)
    except (agent.AgentError, gitsafe.GitError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    s.change = {**s.change, "head_commit": result["head_commit"], "commit_message": result["message"]}
    s.stage = "committed"
    _step(db, s, user, "approval", f"committed {result['head_commit'][:12]} on {s.branch} (local work tree; nothing pushed)",
          {"decision": "committed", "commit": result["head_commit"]})
    agent._task_event(db, s, "ai_committed", {"commit": result["head_commit"], "branch": s.branch}, user_id=user.id)
    audit(db, request, "agent.committed", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"commit": result["head_commit"], "branch": s.branch})
    db.commit()
    return session_payload(db, s, full=True)


def _remote_action(db: Session, s: AgentSession, user: User, action: str, stage: str, kind: str, request: Request) -> dict:
    _require_idle(db, s)
    if s.stage != stage:
        raise HTTPException(status_code=409, detail=f"'{kind}' needs stage '{stage}' (it is '{s.stage}')")
    repo = db.get(ConnectedRepository, s.repository_id)
    head = (s.change or {}).get("head_commit", "")
    # checked now for a clear answer, and again by the job when it runs
    require_approval(db, user=user, repo=repo, action=action, target_branch=s.branch, subject_hash=head, consume=False)
    job = jobs.enqueue(db, f"agent.{kind}", {"session_id": s.id}, workspace_id=s.workspace_id, user_id=user.id)
    _step(db, s, user, "approval", f"{kind.replace('_', ' ')} requested by {user.display_name}", {"action": action},
          job_id=job.id)
    audit(db, request, f"agent.{kind}", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"branch": s.branch, "commit": head, "job_id": job.id})
    db.commit()
    return {"job_id": job.id}


@router.post("/agent/sessions/{session_id}/push")
def push(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return _remote_action(db, _session(db, user, session_id), user, "push", "committed", "push", request)


@router.post("/agent/sessions/{session_id}/pull-request")
def pull_request(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return _remote_action(db, _session(db, user, session_id), user, "open_pr", "pushed", "open_pr", request)


@router.post("/agent/sessions/{session_id}/close")
def close(session_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    _require_idle(db, s)
    s.stage = "closed"
    agent.discard_work(s.id)
    _step(db, s, user, "stage", f"session closed by {user.display_name}; local work tree removed", {"stage": "closed"})
    audit(db, request, "agent.closed", user=user, workspace_id=s.workspace_id, target_type="agent_session", target_id=s.id)
    db.commit()
    return session_payload(db, s, full=True)
