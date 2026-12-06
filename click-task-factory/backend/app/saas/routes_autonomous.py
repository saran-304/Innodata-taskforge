"""/api/v1: Autonomous Task Agent routes.

This provides the API for the autonomous task automation agent that uses Ollama.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas import autonomous_agent, gitsafe, jobs
from app.saas.autonomous_agent import AutonomousAgentError
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import (
    AgentSession,
    AgentStep,
    ConnectedRepository,
    Job,
    RepositoryCommit,
    RepositoryIndex,
    User,
)
from app.saas.repo_jobs import git_dir_of

router = APIRouter(prefix="/api/v1", tags=["autonomous-agent"])


class RequirementsIn(BaseModel):
    requirements: str = Field(min_length=10, max_length=5000,
                             description="User requirements for the autonomous agent")
    repository_id: int = Field(description="Repository ID to work on")


def _session(db: Session, user: User, session_id: int) -> AgentSession:
    s = db.get(AgentSession, session_id)
    if s is None or s.purpose != "autonomous":
        raise HTTPException(status_code=404, detail="autonomous agent session not found")
    require_role(db, user, s.workspace_id, "member")
    return s


def _active_job(db: Session, s: AgentSession) -> Job | None:
    from app.saas.routes_agent import active_job
    return active_job(db, s)


def session_payload(db: Session, s: AgentSession, *, full: bool = False) -> dict:
    repo = db.get(ConnectedRepository, s.repository_id)
    out = {
        "id": s.id,
        "workspace_id": s.workspace_id,
        "repository_id": s.repository_id,
        "repository": repo.full_name if repo else None,
        "title": s.title,
        "stage": s.stage,
        "base_commit": s.base_commit,
        "provider": s.provider,
        "model": s.model,
        "plan": s.plan,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
        "cancel_requested": s.cancel_requested,
    }
    if full:
        steps = db.execute(select(AgentStep).where(AgentStep.session_id == s.id)
                          .order_by(AgentStep.id.desc()).limit(200)).all()
        out["steps"] = [{"id": st.id, "kind": st.kind, "role": st.role,
                        "content": st.content, "data": st.data,
                        "job_id": st.job_id, "at": st.created_at.isoformat()}
                       for st in reversed(steps)]
        job = _active_job(db, s)
        out["active_job"] = {"id": job.id, "kind": job.kind, "status": job.status,
                            "error": job.error} if job else None
    return out


@router.get("/workspaces/{workspace_id}/autonomous/status")
def status(workspace_id: int, user: User = Depends(require_user),
           db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    return {"provider": autonomous_agent.provider_status(db, workspace_id)}


@router.post("/workspaces/{workspace_id}/autonomous/sessions")
def create_session(workspace_id: int, body: RequirementsIn, request: Request,
                  user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Create a new autonomous agent session for task automation."""
    require_role(db, user, workspace_id, "member")

    repo_id = body.repository_id

    repo = db.get(ConnectedRepository, repo_id)
    if repo is None or repo.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="repository not found in this workspace")
    if repo.status != "ready" or not repo.storage_path:
        raise HTTPException(status_code=409,
                          detail=f"repository is not ready (status: {repo.status})")

    try:
        sha = gitsafe.resolve_commit(
            git_dir_of(repo),
            repo.default_branch or "HEAD"
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    commit = db.scalar(select(RepositoryCommit).where(
        RepositoryCommit.repository_id == repo.id,
        RepositoryCommit.sha == sha
    ))
    idx = db.scalar(select(RepositoryIndex).where(
        RepositoryIndex.commit_id == commit.id
    )) if commit else None

    if idx is None or idx.status != "ready":
        raise HTTPException(status_code=409,
                          detail=f"commit {sha[:12]} is not indexed yet")

    s = AgentSession(
        workspace_id=workspace_id,
        repository_id=repo.id,
        created_by=user.id,
        base_commit=sha,
        title=f"Autonomous: {body.requirements[:50]}...",
        provider="ollama",
        model="ollama",
        purpose="autonomous",
        stage="new",
    )
    db.add(s)
    db.flush()

    # Record the requirements
    from app.saas.autonomous_agent import record
    record(s.id, "message", "user", body.requirements,
          {"requirements": body.requirements[:500]}, user_id=user.id, db=db)

    audit(db, request, "autonomous.session_created", user=user,
          workspace_id=workspace_id, target_type="autonomous_session",
          target_id=s.id, details={"repository": repo.full_name, "commit": sha})

    db.commit()

    # Start analysis immediately
    job = jobs.enqueue(db, "autonomous.analyze",
                      {"session_id": s.id, "requirements": body.requirements},
                      workspace_id=workspace_id, user_id=user.id)

    return session_payload(db, s, full=True)


@router.get("/autonomous/sessions/{session_id}")
def get_session(session_id: int, user: User = Depends(require_user),
               db: Session = Depends(get_db)):
    return session_payload(db, _session(db, user, session_id), full=True)


@router.post("/autonomous/sessions/{session_id}/cancel")
def cancel(session_id: int, request: Request, user: User = Depends(require_user),
           db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    j = _active_job(db, s)
    if j is None:
        raise HTTPException(status_code=409, detail="nothing is running in this session")
    s.cancel_requested = True
    db.commit()
    cancelled = jobs.cancel_queued(j.id)
    db.refresh(s)

    from app.saas.autonomous_agent import record
    record(s.id, "stage", "user", "cancellation requested",
          {"job_id": j.id}, job_id=j.id, user_id=user.id, db=db)

    audit(db, request, "autonomous.cancel", user=user, workspace_id=s.workspace_id,
          target_type="autonomous_session", target_id=s.id, details={"job_id": j.id})

    db.commit()
    return {"cancelled": True, "job_id": j.id, "was_queued": cancelled}
