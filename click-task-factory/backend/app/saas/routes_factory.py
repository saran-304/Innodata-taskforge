"""/api/v1: task factory for imported repositories, overview counts, and evidence exports.

Model-driven steps run as background jobs (one at a time per session). Selecting candidates is a
person's call. Every validity verdict comes from the server's sandbox runs (``factory_gen.validate``);
no route accepts a verdict from a client or from the model.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.saas import agent, factory_gen, factory_package, gitsafe, jobs, sandbox
from app.saas import config as cfg
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import (
    AgentSession,
    AgentStep,
    CodingTask,
    ConnectedRepository,
    Job,
    RepositoryCommit,
    RepositoryIndex,
    User,
    ValidationResult,
    ValidationRun,
)
from app.saas.routes_tasks import task_payload

router = APIRouter(prefix="/api/v1", tags=["task-factory"])
ACTIVE = ("queued", "running")
# action -> (job kind, stages it may start from, needs Gemini)
ACTIONS = {
    "environment": ("factory.baseline", ("new", "environment", "analysed", "discovered"), False),
    "analyse": ("agent.analyse", ("environment", "analysed", "discovered"), True),
    "discover": ("factory.discover", ("analysed", "discovered"), True),
}
WORKFLOW = [
    ("repository", "Repository and starting commit"),
    ("environment", "Test environment (existing suite in the sandbox)"),
    ("analyse", "Analyse the repository (Gemini)"),
    ("discover", "Discover task candidates (Gemini)"),
    ("select", "Select candidates (you)"),
    ("generate", "Generate specification, reference and feature tests (Gemini)"),
    ("static", "Static checks and acceptance-criterion mapping"),
    ("nop", "NOP: feature tests fail on the starting commit"),
    ("oracle", "Oracle and regression: reference passes, nothing breaks"),
    ("wrong_solutions", "Wrong-solution probes and duplicate check"),
    ("package", "Harbor package and evidence"),
]


class FactorySessionIn(BaseModel):
    repository_id: int
    ref: str = Field(default="", max_length=200)


class GenerateIn(BaseModel):
    candidate_ids: list[str] = Field(min_length=1, max_length=5)


class CandidateIn(BaseModel):
    title: str = Field(min_length=5, max_length=200)
    summary: str = Field(min_length=20, max_length=2000)
    category: str = Field(default="feature", max_length=32)
    difficulty: str = Field(default="medium", max_length=10)


def _session(db: Session, user: User, session_id: int, minimum: str = "member") -> AgentSession:
    s = db.get(AgentSession, session_id)
    if s is None or s.purpose != "factory":
        raise HTTPException(status_code=404, detail="task-generation session not found")
    require_role(db, user, s.workspace_id, minimum)
    return s


def active_job(db: Session, s: AgentSession) -> Job | None:
    rows = db.scalars(select(Job).where(Job.workspace_id == s.workspace_id, Job.status.in_(ACTIVE),
                                        (Job.kind.like("factory.%")) | (Job.kind == "agent.analyse"))
                      .order_by(Job.created_at.desc())).all()
    return next((j for j in rows if int((j.params or {}).get("session_id") or 0) == s.id), None)


def _brief(j: Job | None) -> dict | None:
    if j is None:
        return None
    return {"id": j.id, "kind": j.kind, "status": j.status, "error": j.error, "result": j.result,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "finished_at": j.finished_at.isoformat() if j.finished_at else None}


def _session_tasks(db: Session, s: AgentSession) -> list[CodingTask]:
    rows = db.scalars(select(CodingTask).where(CodingTask.repository_id == s.repository_id,
                                               CodingTask.source == "generated").order_by(CodingTask.id)).all()
    return [t for t in rows if int((t.spec or {}).get("session_id") or 0) == s.id]


def _task_brief(t: CodingTask) -> dict:
    spec = t.spec or {}
    return {"id": t.id, "slug": t.slug, "title": t.title, "status": t.status, "category": t.category,
            "difficulty": spec.get("difficulty"), "candidate_id": (spec.get("candidate") or {}).get("id"),
            "quality_score": t.quality_score, "valid": t.quality_accepted, "error": spec.get("error"),
            "attempts": spec.get("attempts", []), "has_package": bool(t.package_path)}


def session_payload(db: Session, s: AgentSession, *, full: bool = False) -> dict:
    repo = db.get(ConnectedRepository, s.repository_id)
    b = (s.tests or {}).get("baseline") or {}
    out = {"id": s.id, "workspace_id": s.workspace_id, "repository_id": s.repository_id,
           "repository": repo.full_name if repo else None, "base_commit": s.base_commit, "stage": s.stage,
           "model": s.model, "title": s.title, "tokens": {"input": s.tokens_in, "output": s.tokens_out},
           "created_at": s.created_at.isoformat(), "updated_at": s.updated_at.isoformat(),
           "active_job": _brief(active_job(db, s)),
           "environment": {k: b.get(k) for k in ("status", "reason", "counts", "test_count", "usable", "ran_at",
                                                 "duration_s", "command", "image", "limits", "network", "requirements",
                                                 "install")} if b else None}
    tasks = _session_tasks(db, s)
    out["task_counts"] = {"total": len(tasks), "valid": sum(t.status == "valid" for t in tasks)}
    if full:
        out.update(analysis=s.analysis, candidates=s.suggestions, workflow=WORKFLOW,
                   tasks=[_task_brief(t) for t in tasks])
        if b:
            out["environment"]["output_tail"] = (b.get("output_tail") or "")[-6000:]
            out["environment"]["not_passing"] = (b.get("not_passing") or [])[:50]
        steps = db.execute(select(AgentStep, User.display_name).outerjoin(User, User.id == AgentStep.user_id)
                           .where(AgentStep.session_id == s.id).order_by(AgentStep.id.desc()).limit(300)).all()
        out["steps"] = [{"id": st.id, "kind": st.kind, "role": st.role, "content": st.content, "data": st.data,
                         "by": name, "at": st.created_at.isoformat()} for st, name in reversed(steps)]
        jl = db.scalars(select(Job).where(Job.workspace_id == s.workspace_id,
                                          (Job.kind.like("factory.%")) | (Job.kind == "agent.analyse"))
                        .order_by(Job.created_at.desc()).limit(200)).all()
        out["jobs"] = [_brief(j) for j in jl if int((j.params or {}).get("session_id") or 0) == s.id][:20]
    return out


# ------------------------------------------------------------------ status, overview


@router.get("/workspaces/{workspace_id}/factory/status")
def status(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    ok, why = sandbox.status()
    return {"provider": agent.provider_status(db, workspace_id),
            "sandbox": {"available": ok, "detail": why, "image": sandbox.image(), "limits": sandbox._limits(),
                        "offline_wheels": sandbox.vendored_wheels() is not None},
            "supports": ["Python repositories tested with pytest"], "repairs": factory_gen.max_repairs(),
            "gates": [{"id": g, "label": factory_gen.GATE_LABELS[g]} for g in factory_gen.GATES], "workflow": WORKFLOW}


@router.get("/workspaces/{workspace_id}/overview")
def overview(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Counts straight from the database; nothing is estimated."""
    require_role(db, user, workspace_id)
    repos = db.scalars(select(ConnectedRepository).where(ConnectedRepository.workspace_id == workspace_id)).all()
    tasks = db.scalars(select(CodingTask).where(CodingTask.workspace_id == workspace_id)).all()
    runs = db.scalar(select(func.count(ValidationRun.id)).where(ValidationRun.workspace_id == workspace_id)) or 0
    by_status: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for t in tasks:
        by_status[t.status] = by_status.get(t.status, 0) + 1
        by_source[t.source] = by_source.get(t.source, 0) + 1
    last = db.execute(select(ValidationRun, ConnectedRepository.full_name)
                      .join(ConnectedRepository, ConnectedRepository.id == ValidationRun.repository_id)
                      .where(ValidationRun.workspace_id == workspace_id)
                      .order_by(ValidationRun.id.desc()).limit(8)).all()
    sessions = db.scalar(select(func.count(AgentSession.id)).where(AgentSession.workspace_id == workspace_id,
                                                                    AgentSession.purpose == "factory")) or 0
    ok, why = sandbox.status()
    return {
        "repositories": {"total": len(repos), "ready": sum(r.status == "ready" for r in repos),
                         "importing": sum(r.status in ("queued", "importing", "indexing") for r in repos),
                         "error": sum(r.status == "error" for r in repos)},
        "tasks": {"total": len(tasks), "by_status": by_status, "by_source": by_source,
                  "valid": sum(bool(t.quality_accepted) for t in tasks if t.source == "generated")
                  + sum(t.status == "validated" for t in tasks if t.source != "generated")},
        "validation_runs": runs, "generation_sessions": sessions,
        "recent_runs": [{"id": r.id, "run": r.run_key, "repository": name, "engine": r.engine, "all_valid": r.all_valid,
                         "generated_at": r.generated_at} for r, name in last],
        "sandbox": {"available": ok, "detail": why},
        "gemini": {k: v for k, v in agent.provider_status(db, workspace_id).items()
                   if k in ("ready", "model", "reason", "connected", "configured")},
    }


# ------------------------------------------------------------------ sessions


@router.get("/workspaces/{workspace_id}/factory/sessions")
def list_sessions(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(AgentSession).where(AgentSession.workspace_id == workspace_id,
                                                 AgentSession.purpose == "factory")
                      .order_by(AgentSession.updated_at.desc()).limit(100)).all()
    return {"sessions": [session_payload(db, s) for s in rows]}


@router.post("/workspaces/{workspace_id}/factory/sessions")
def create_session(workspace_id: int, body: FactorySessionIn, request: Request, user: User = Depends(require_user),
                   db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "member")
    repo = db.get(ConnectedRepository, body.repository_id)
    if repo is None or repo.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="repository not found in this workspace")
    if repo.status != "ready" or not repo.storage_path:
        raise HTTPException(status_code=409, detail=f"repository is not ready (status: {repo.status})")
    if body.ref.strip():
        try:
            sha = gitsafe.resolve_commit(agent.git_dir_of(repo), body.ref.strip())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    else:  # the most recently indexed commit (for the sample: the pinned commit it was imported at)
        latest = db.scalar(select(RepositoryCommit.sha).join(RepositoryIndex, RepositoryIndex.commit_id == RepositoryCommit.id)
                           .where(RepositoryCommit.repository_id == repo.id, RepositoryIndex.status == "ready")
                           .order_by(RepositoryIndex.id.desc()))
        if latest is None:
            raise HTTPException(status_code=409, detail="no commit of this repository is indexed yet")
        sha = latest
    commit = db.scalar(select(RepositoryCommit).where(RepositoryCommit.repository_id == repo.id, RepositoryCommit.sha == sha))
    idx = db.scalar(select(RepositoryIndex).where(RepositoryIndex.commit_id == commit.id)) if commit else None
    if idx is None or idx.status != "ready":
        raise HTTPException(status_code=409, detail=f"commit {sha[:12]} is not indexed yet: index it in Repositories first")
    s = AgentSession(workspace_id=workspace_id, repository_id=repo.id, created_by=user.id, base_commit=sha,
                     purpose="factory", title=f"Tasks from {repo.full_name} @ {sha[:7]}"[:200],
                     model=agent.provider_status(db, workspace_id)["model"])
    db.add(s)
    db.flush()
    agent.record(s.id, "stage", "user", f"task generation started on {repo.full_name} at {sha[:12]}",
                 {"stage": "new", "commit": sha}, user_id=user.id, db=db)
    audit(db, request, "factory.session_created", user=user, workspace_id=workspace_id, target_type="agent_session",
          target_id=s.id, details={"repository": repo.full_name, "commit": sha})
    db.commit()
    return session_payload(db, s, full=True)


@router.get("/factory/sessions/{session_id}")
def get_session(session_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    return session_payload(db, _session(db, user, session_id), full=True)


def _enqueue(db: Session, s: AgentSession, user: User, kind: str, needs_model: bool, params: dict | None = None) -> Job:
    if active_job(db, s) is not None:
        raise HTTPException(status_code=409, detail="a step is already running in this session; wait for it or cancel it")
    if needs_model:
        try:
            agent.resolve_conf(db, s.workspace_id)
        except (agent.AgentError, agent.gemini.GeminiError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
    ok, why = sandbox.status()
    if kind in ("factory.baseline", "factory.generate", "factory.validate") and not ok:
        raise HTTPException(status_code=409, detail=f"the test sandbox is not available: {why}")
    s.cancel_requested = False
    return jobs.enqueue(db, kind, {"session_id": s.id, **(params or {})}, workspace_id=s.workspace_id, user_id=user.id)


def _require_environment(s: AgentSession) -> None:
    if not ((s.tests or {}).get("baseline") or {}).get("usable"):
        raise HTTPException(status_code=409, detail="run the test-environment step first: the existing suite must run "
                                                    "in the sandbox with at least one passing test")


@router.post("/factory/sessions/{session_id}/run/{action}")
def run_action(session_id: int, action: str, request: Request, user: User = Depends(require_user),
               db: Session = Depends(get_db)):
    if action not in ACTIONS:
        raise HTTPException(status_code=404, detail="unknown action")
    s = _session(db, user, session_id)
    kind, stages, needs_model = ACTIONS[action]
    if s.stage not in stages:
        raise HTTPException(status_code=409, detail=f"'{action}' is not possible at stage '{s.stage}'")
    if action != "environment":
        _require_environment(s)
    job = _enqueue(db, s, user, kind, needs_model)
    agent.record(s.id, "message", "user", f"started: {action}", {"action": action}, job_id=job.id, user_id=user.id, db=db)
    audit(db, request, f"factory.{action}", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"job_id": job.id})
    db.commit()
    return {"job_id": job.id, "session": session_payload(db, s)}


@router.post("/factory/sessions/{session_id}/candidates")
def add_candidate(session_id: int, body: CandidateIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """A person may describe a task of their own; it is generated and validated like any other."""
    s = _session(db, user, session_id)
    if s.stage not in ("analysed", "discovered"):
        raise HTTPException(status_code=409, detail="analyse the repository first")
    if active_job(db, s) is not None:
        raise HTTPException(status_code=409, detail="wait for the running step to finish")
    cands = list(s.suggestions or [])
    n = sum(str(c.get("id", "")).startswith("u") for c in cands) + 1
    cands.append({"id": f"u{n}", "title": body.title.strip(), "summary": body.summary.strip(),
                  "category": body.category if body.category in factory_gen.CATEGORIES else "feature",
                  "difficulty": body.difficulty if body.difficulty in factory_gen.DIFFICULTY else "medium",
                  "motivation": "described by a person", "testability": "", "evidence": [], "by": user.display_name})
    s.suggestions, s.stage = cands, "discovered"
    agent.record(s.id, "message", "user", f"candidate added: {body.title.strip()}", None, user_id=user.id, db=db)
    db.commit()
    return session_payload(db, s, full=True)


@router.post("/factory/sessions/{session_id}/generate")
def generate(session_id: int, body: GenerateIn, request: Request, user: User = Depends(require_user),
             db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    if s.stage != "discovered":
        raise HTTPException(status_code=409, detail="discover or add candidates first")
    _require_environment(s)
    known = {c.get("id") for c in s.suggestions or [] if isinstance(c, dict)}
    ids = [i for i in dict.fromkeys(body.candidate_ids) if i in known]
    if not ids:
        raise HTTPException(status_code=422, detail="select at least one of the session's candidates")
    job = _enqueue(db, s, user, "factory.generate", True, {"candidate_ids": ids})
    agent.record(s.id, "message", "user", f"generate {len(ids)} task(s): {', '.join(ids)}", {"candidate_ids": ids},
                 job_id=job.id, user_id=user.id, db=db)
    audit(db, request, "factory.generate", user=user, workspace_id=s.workspace_id, target_type="agent_session",
          target_id=s.id, details={"job_id": job.id, "candidates": ids})
    db.commit()
    return {"job_id": job.id}


@router.post("/factory/sessions/{session_id}/cancel")
def cancel(session_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = _session(db, user, session_id)
    j = active_job(db, s)
    if j is None:
        raise HTTPException(status_code=409, detail="nothing is running in this session")
    s.cancel_requested = True
    db.commit()
    was_queued = jobs.cancel_queued(j.id)
    agent.record(s.id, "stage", "user", "cancellation requested", {"job_id": j.id}, user_id=user.id, db=db)
    db.commit()
    return {"cancelled": True, "job_id": j.id, "was_queued": was_queued}


# ------------------------------------------------------------------ tasks: validation, files, exports


def _task(db: Session, user: User, task_id: int, minimum: str = "member") -> CodingTask:
    t = db.get(CodingTask, task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="task not found")
    require_role(db, user, t.workspace_id, minimum)
    return t


@router.post("/tasks/{task_id}/validate")
def revalidate(task_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id, "member")
    if t.source != "generated":
        raise HTTPException(status_code=409, detail="the built-in Click tasks are validated with Harbor by the factory "
                                                    "pipeline; see Validation")
    running = db.scalars(select(Job).where(Job.kind == "factory.validate", Job.status.in_(ACTIVE),
                                           Job.workspace_id == t.workspace_id)).all()
    if any(int((j.params or {}).get("task_id") or 0) == t.id for j in running):
        raise HTTPException(status_code=409, detail="a validation of this task is already running")
    ok, why = sandbox.status()
    if not ok:
        raise HTTPException(status_code=409, detail=f"the test sandbox is not available: {why}")
    job = jobs.enqueue(db, "factory.validate", {"task_id": t.id}, workspace_id=t.workspace_id, user_id=user.id)
    audit(db, request, "factory.validate", user=user, workspace_id=t.workspace_id, target_type="coding_task",
          target_id=t.id, details={"job_id": job.id})
    db.commit()
    return {"job_id": job.id}


def _task_dir(t: CodingTask) -> Path | None:
    sid = int((t.spec or {}).get("session_id") or 0)
    if t.source != "generated" or not sid:
        return None
    return factory_gen.factory_root(sid) / "tasks" / t.slug


def _read(p: Path, limit: int = 400_000) -> str | None:
    return p.read_text("utf-8", "replace")[:limit] if p.is_file() else None


@router.get("/tasks/{task_id}/files")
def task_files(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Reference patch, feature tests, instruction and latest evidence of a generated task."""
    t = _task(db, user, task_id)
    d = _task_dir(t)
    if d is None:
        raise HTTPException(status_code=404, detail="files are available for generated tasks")
    pkg = d / "package"
    latest = _read(d / "evidence" / "latest.json", 4_000_000)
    return {"reference_patch": _read(d / "source" / "reference.patch"),
            "feature_tests": _read(d / "source" / "tests" / "feature_test.py"),
            "instruction": _read(pkg / "instruction.md"), "task_toml": _read(pkg / "task.toml"),
            "evidence": json.loads(latest) if latest else None,
            "package_files": sorted(p.relative_to(pkg).as_posix() for p in pkg.rglob("*") if p.is_file()) if pkg.is_dir() else [],
            "evidence_dir": str((d / "evidence").relative_to(cfg.CONFIG.data_dir)) if (d / "evidence").is_dir() else None}


def _task_export(db: Session, t: CodingTask) -> dict:
    repo = db.get(ConnectedRepository, t.repository_id)
    out = task_payload(t, repo)
    results = db.execute(select(ValidationResult, ValidationRun).join(ValidationRun, ValidationRun.id == ValidationResult.run_id)
                         .where(ValidationResult.task_id == t.id).order_by(ValidationRun.id.desc())).all()
    out["validations"] = [{"run": run.run_key, "engine": run.engine, "generated_at": run.generated_at, "valid": r.valid,
                           "nop_reward": r.nop_reward, "oracle_reward": r.oracle_reward, "lint_passed": r.lint_passed,
                           "regression_no_new_failures": r.regression_no_new_failures, "details": r.details,
                           "evidence_path": run.evidence_path} for r, run in results]
    d = _task_dir(t)
    if d is not None:
        out["feature_tests"] = _read(d / "source" / "tests" / "feature_test.py")
        out["reference_patch"] = _read(d / "source" / "reference.patch")
    out["exported_at"] = factory_gen._now()
    return out


def _task_markdown(db: Session, t: CodingTask) -> str:
    d = _task_dir(t)
    latest = (d / "evidence" / "latest.json") if d else None
    if latest and latest.is_file():
        ev = json.loads(latest.read_text())
        spec = {**(t.spec or {}), "title": t.title}
        report = {**ev, "pass_to_pass": [None] * int(ev.get("pass_to_pass_count") or 0)}
        md = factory_package.evidence_markdown(spec, report)
        if d and (d / "source" / "reference.patch").is_file():
            md += "\n\n## Reference implementation\n\n```diff\n" + (d / "source" / "reference.patch").read_text()[:200_000] + "\n```\n"
        if d and (d / "source" / "tests" / "feature_test.py").is_file():
            md += "\n## Feature tests\n\n```python\n" + (d / "source" / "tests" / "feature_test.py").read_text()[:200_000] + "\n```\n"
        return md
    data = _task_export(db, t)
    lines = [f"# {t.title}", "", f"- Repository: {data['repository']} at `{t.starting_commit}`",
             f"- Source: {t.source} · status: {t.status}", "", "## Validation runs", ""]
    for v in data["validations"]:
        lines.append(f"- {v['generated_at']} {v['engine']}: valid={v['valid']} nop={v['nop_reward']} oracle={v['oracle_reward']}")
    spec = t.spec or {}
    if spec.get("description") or spec.get("instruction"):
        lines += ["", "## Description", "", str(spec.get("description") or spec.get("instruction"))]
    return "\n".join(lines) + "\n"


@router.get("/tasks/{task_id}/export.json")
def export_json(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id)
    return Response(json.dumps(_task_export(db, t), indent=1, default=str), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{t.slug}.json"'})


@router.get("/tasks/{task_id}/export.md")
def export_md(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id)
    return PlainTextResponse(_task_markdown(db, t), media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="{t.slug}.md"'})


@router.get("/tasks/{task_id}/package.zip")
def export_package(task_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    t = _task(db, user, task_id)
    pkg = _package_dir(t)
    if pkg is None:
        raise HTTPException(status_code=404, detail="no package: only tasks that passed every check are packaged")
    return Response(factory_package.zip_dir(pkg, t.slug), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{t.slug}.zip"'})


def _package_dir(t: CodingTask) -> Path | None:
    from app.saas.app_setup import STATE

    if t.source == "generated":
        if not t.package_path:
            return None
        p = (cfg.CONFIG.data_dir / t.package_path).resolve()
        return p if p.is_dir() and cfg.CONFIG.data_dir.resolve() in p.parents else None
    settings = STATE.get("settings")
    if settings is None:
        return None
    root = Path(settings.packages_dir).resolve()
    p = (root / t.slug).resolve()
    return p if p.is_dir() and root in p.parents and t.status == "validated" else None


@router.get("/workspaces/{workspace_id}/exports/tasks.json")
def export_all_json(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    tasks = db.scalars(select(CodingTask).where(CodingTask.workspace_id == workspace_id).order_by(CodingTask.id)).all()
    body = {"exported_at": factory_gen._now(), "count": len(tasks), "tasks": [_task_export(db, t) for t in tasks]}
    return Response(json.dumps(body, indent=1, default=str), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="devfactory-tasks.json"'})


@router.get("/workspaces/{workspace_id}/exports/tasks.md")
def export_all_md(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    tasks = db.scalars(select(CodingTask).where(CodingTask.workspace_id == workspace_id).order_by(CodingTask.id)).all()
    repos = {r.id: r.full_name for r in db.scalars(select(ConnectedRepository).where(
        ConnectedRepository.workspace_id == workspace_id)).all()}
    lines = ["# DEVFACTORY task report", "", f"Exported {factory_gen._now()} · {len(tasks)} task(s)", "",
             "| Task | Repository | Source | Status | Category | Starting commit |", "|---|---|---|---|---|---|"]
    for t in tasks:
        lines.append(f"| {t.title.replace('|', '/')} | {repos.get(t.repository_id, '')} | {t.source} | {t.status} | "
                     f"{t.category} | `{t.starting_commit[:12]}` |")
    for t in tasks:
        if t.source == "generated":
            lines += ["", "---", "", _task_markdown(db, t)]
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="devfactory-tasks.md"'})


@router.get("/workspaces/{workspace_id}/exports/packages.zip")
def export_all_packages(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Every packaged task of the workspace (generated tasks that passed every check, and validated built-in tasks)."""
    import io
    import zipfile

    require_role(db, user, workspace_id)
    tasks = db.scalars(select(CodingTask).where(CodingTask.workspace_id == workspace_id).order_by(CodingTask.id)).all()
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for t in tasks:
            pkg = _package_dir(t)
            if pkg is None:
                continue
            n += 1
            for p in sorted(pkg.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    zf.write(p, f"devfactory-tasks/{t.slug}/{p.relative_to(pkg).as_posix()}")
        zf.writestr("devfactory-tasks/MANIFEST.json", json.dumps(
            {"exported_at": factory_gen._now(), "packages": n}, indent=1))
    if n == 0:
        raise HTTPException(status_code=404, detail="no packaged tasks yet")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="devfactory-tasks.zip"'})


def cleanup_session_files(session_id: int) -> None:  # used by tests
    shutil.rmtree(factory_gen.factory_root(session_id), ignore_errors=True)
