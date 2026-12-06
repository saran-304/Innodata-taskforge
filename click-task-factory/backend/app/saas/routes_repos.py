"""/api/v1: connected repositories, commits, indexes, explorer, search."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.saas import config as cfg
from app.saas import gitsafe, limits, ratelimit
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user, workspace_or_404
from app.saas.jobs import enqueue
from app.saas.models import (
    BlobAnalysis,
    ConnectedRepository,
    GithubConnection,
    Job,
    RepositoryCommit,
    RepositoryFile,
    RepositoryIndex,
    UsageRecord,
    User,
)
from app.saas.routes_workspaces import job_payload

router = APIRouter(prefix="/api/v1", tags=["repositories"])
MAX_VIEW_BYTES = 512 * 1024


class ImportIn(BaseModel):
    url: str = Field(max_length=300)
    ref: str = Field(default="", max_length=200)
    source: str = Field(default="url")  # url | github
    private: bool = False
    installation_id: int | None = None  # a GitHub App installation linked to this workspace


class RefIn(BaseModel):
    ref: str = Field(min_length=1, max_length=200)


def repo_payload(r: ConnectedRepository) -> dict:
    return {
        "id": r.id, "workspace_id": r.workspace_id, "full_name": r.full_name, "owner": r.owner, "name": r.name,
        "clone_url": r.clone_url, "visibility": r.visibility, "source": r.source, "default_branch": r.default_branch,
        "status": r.status, "error": r.error, "size_kb": r.size_kb,
        "last_fetched_at": r.last_fetched_at.isoformat() if r.last_fetched_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "browsable": bool(r.storage_path),
        "installation_id": r.installation_id,
    }


def _repo(db: Session, user: User, repo_id: int, minimum: str = "member") -> ConnectedRepository:
    repo = db.get(ConnectedRepository, repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="repository not found")
    require_role(db, user, repo.workspace_id, minimum)  # 404 for non-members
    return repo


def _git_dir(repo: ConnectedRepository) -> Path:
    if not repo.storage_path or repo.status != "ready":
        if repo.source == "builtin":
            raise HTTPException(status_code=409, detail="the built-in factory repository is browsed in the factory dashboard (/factory)")
        raise HTTPException(status_code=409, detail=f"repository is not ready (status: {repo.status})")
    return Path(repo.storage_path)


def _index(db: Session, repo: ConnectedRepository, commit: str | None) -> tuple[RepositoryIndex, RepositoryCommit]:
    q = select(RepositoryIndex, RepositoryCommit).join(RepositoryCommit, RepositoryCommit.id == RepositoryIndex.commit_id).where(
        RepositoryIndex.repository_id == repo.id)
    if commit:
        q = q.where(RepositoryCommit.sha.startswith(commit.lower()))
    q = q.where(RepositoryIndex.status == "ready").order_by(RepositoryIndex.finished_at.desc())
    row = db.execute(q).first()
    if row is None:
        raise HTTPException(status_code=404, detail="no finished index for this repository/commit yet")
    return row[0], row[1]


@router.get("/workspaces/{workspace_id}/repositories")
def list_repositories(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    repos = db.scalars(select(ConnectedRepository).where(ConnectedRepository.workspace_id == workspace_id)
                       .order_by(ConnectedRepository.created_at.desc())).all()
    out = []
    for r in repos:
        p = repo_payload(r)
        latest = db.execute(
            select(RepositoryIndex.status, RepositoryCommit.sha, RepositoryIndex.files_total)
            .join(RepositoryCommit, RepositoryCommit.id == RepositoryIndex.commit_id)
            .where(RepositoryIndex.repository_id == r.id).order_by(RepositoryIndex.id.desc()).limit(1)
        ).first()
        p["latest_index"] = {"status": latest[0], "commit": latest[1], "files": latest[2]} if latest else None
        out.append(p)
    return out


@router.post("/workspaces/{workspace_id}/repositories", dependencies=[Depends(ratelimit.limit("repo-import", 20, 3600))])
def import_repository(workspace_id: int, body: ImportIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "member")
    ws = workspace_or_404(db, workspace_id)
    try:
        ref = gitsafe.parse_repo_url(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if body.ref and not (gitsafe.SHA_RE.match(body.ref) or gitsafe.REF_RE.match(body.ref)):
        raise HTTPException(status_code=422, detail="invalid branch or commit")
    source = "github" if body.source == "github" or body.installation_id else "url"
    installation, private = None, body.private
    if body.installation_id is not None:
        from app.saas import github_app
        from app.saas.models import GithubInstallation

        installation = db.get(GithubInstallation, body.installation_id)
        if installation is None or installation.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="GitHub installation not found in this workspace")
        try:  # GitHub confirms the installation can read this repository before anything is cloned
            meta = github_app.repository(db, installation, ref.owner, ref.name)
        except github_app.GithubAppError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc))
        private = bool(meta.get("private"))
    elif body.private:
        if source != "github" or db.scalar(select(GithubConnection.id).where(GithubConnection.user_id == user.id)) is None:
            raise HTTPException(status_code=409, detail="connect GitHub (with private-repository access) to import a private repository")
    count = db.scalar(select(func.count()).select_from(ConnectedRepository).where(ConnectedRepository.workspace_id == workspace_id))
    limits.enforce(count, ws.plan, "repositories")
    if db.scalar(select(ConnectedRepository.id).where(ConnectedRepository.workspace_id == workspace_id,
                                                      ConnectedRepository.full_name == ref.full_name)):
        raise HTTPException(status_code=409, detail=f"{ref.full_name} is already in this workspace")
    repo = ConnectedRepository(
        workspace_id=workspace_id, owner=ref.owner, name=ref.name, full_name=ref.full_name, clone_url=ref.clone_url,
        visibility="private" if private else "public", source=source, status="pending", added_by=user.id,
        installation_id=installation.id if installation else None)
    db.add(repo)
    db.flush()
    job = enqueue(db, "repo.import", {"repository_id": repo.id, "ref": body.ref}, workspace_id=workspace_id, user_id=user.id)
    audit(db, request, "repository.import_requested", user=user, workspace_id=workspace_id, target_type="repository",
          target_id=repo.id, details={"full_name": ref.full_name, "ref": body.ref or "(default branch)", "source": source})
    db.commit()
    return {"repository": repo_payload(repo), "job": job_payload(job)}


@router.get("/repositories/{repo_id}")
def get_repository(repo_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    out = repo_payload(repo)
    commits = db.scalars(select(RepositoryCommit).where(RepositoryCommit.repository_id == repo.id)
                         .order_by(RepositoryCommit.created_at.desc())).all()
    idx = {i.commit_id: i for i in db.scalars(select(RepositoryIndex).where(RepositoryIndex.repository_id == repo.id))}
    out["commits"] = [
        {"id": c.id, "sha": c.sha, "branch": c.branch, "subject": c.subject, "author": c.author, "pinned": c.pinned,
         "committed_at": c.committed_at.isoformat() if c.committed_at else None,
         "index": ({"id": idx[c.id].id, "status": idx[c.id].status, "files": idx[c.id].files_total,
                    "analysed": idx[c.id].files_analyzed, "reused": idx[c.id].blobs_reused, "error": idx[c.id].error,
                    "finished_at": idx[c.id].finished_at.isoformat() if idx[c.id].finished_at else None}
                   if c.id in idx else None)}
        for c in commits
    ]
    jobs = db.scalars(select(Job).where(Job.workspace_id == repo.workspace_id).order_by(Job.created_at.desc()).limit(50)).all()
    out["jobs"] = [job_payload(j) for j in jobs if str(j.params.get("repository_id")) == str(repo.id)][:15]
    if repo.storage_path and repo.status == "ready":
        try:
            out["branches"] = gitsafe.branches(Path(repo.storage_path))[:200]
        except gitsafe.GitError:
            out["branches"] = []
    return out


@router.get("/repositories/{repo_id}/log")
def repository_log(repo_id: int, ref: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    try:
        return gitsafe.recent_commits(_git_dir(repo), ref or repo.default_branch or "HEAD", 30)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/repositories/{repo_id}/fetch")
def fetch_repository(repo_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    _git_dir(repo)
    job = enqueue(db, "repo.fetch", {"repository_id": repo.id}, workspace_id=repo.workspace_id, user_id=user.id)
    audit(db, request, "repository.fetch_requested", user=user, workspace_id=repo.workspace_id, target_type="repository", target_id=repo.id)
    db.commit()
    return job_payload(job)


@router.post("/repositories/{repo_id}/commits")
def pin_commit(repo_id: int, body: RefIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Resolve a branch or commit, pin it, and queue an index of it."""
    from app.saas.repo_jobs import record_commit

    repo = _repo(db, user, repo_id)
    git_dir = _git_dir(repo)
    try:
        sha = gitsafe.resolve_commit(git_dir, body.ref)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    is_sha = bool(gitsafe.SHA_RE.match(body.ref))
    commit = record_commit(db, repo, sha, branch="" if is_sha else body.ref, pinned=True)
    idx = db.scalar(select(RepositoryIndex).where(RepositoryIndex.commit_id == commit.id))
    job = None
    if idx is None or idx.status in ("error",):
        if idx is None:
            db.add(RepositoryIndex(repository_id=repo.id, commit_id=commit.id, status="queued"))
        job = enqueue(db, "repo.index", {"repository_id": repo.id, "commit_id": commit.id}, workspace_id=repo.workspace_id, user_id=user.id)
    audit(db, request, "repository.commit_pinned", user=user, workspace_id=repo.workspace_id, target_type="repository",
          target_id=repo.id, details={"ref": body.ref, "sha": sha})
    db.commit()
    return {"sha": sha, "commit_id": commit.id, "job": job_payload(job) if job else None}


@router.delete("/repositories/{repo_id}")
def delete_repository(repo_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id, "admin")
    active = db.scalars(select(Job).where(Job.workspace_id == repo.workspace_id, Job.status.in_(("queued", "running")))).all()
    if any(str(j.params.get("repository_id")) == str(repo.id) for j in active):
        raise HTTPException(status_code=409, detail="a job for this repository is still queued or running")
    path = Path(repo.storage_path) if repo.storage_path else None
    full_name, ws_id = repo.full_name, repo.workspace_id
    db.delete(repo)
    audit(db, request, "repository.removed", user=user, workspace_id=ws_id, target_type="repository", target_id=repo_id,
          details={"full_name": full_name})
    db.commit()
    root = cfg.CONFIG.repos_dir.resolve()
    if path and root in path.resolve().parents:
        shutil.rmtree(path, ignore_errors=True)
    return {"removed": repo_id}


@router.get("/repositories/{repo_id}/intelligence")
def intelligence(repo_id: int, commit: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    idx, c = _index(db, repo, commit or None)
    return {
        "repository": repo.full_name, "commit": c.sha, "branch": c.branch, "subject": c.subject,
        "indexed_at": idx.finished_at.isoformat() if idx.finished_at else None,
        "files_total": idx.files_total, "files_analysed": idx.files_analyzed, "blobs_reused": idx.blobs_reused,
        "summary": idx.summary,
        "ai_summary": {"available": False, "reason": "AI architecture summaries need a workspace AI provider that passed a connection test"},
    }


@router.get("/repositories/{repo_id}/tree")
def tree(repo_id: int, commit: str = "", prefix: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    """One directory level of the indexed tree."""
    repo = _repo(db, user, repo_id)
    idx, c = _index(db, repo, commit or None)
    prefix = prefix.strip("/")
    q = select(RepositoryFile.path, RepositoryFile.size, RepositoryFile.language, RepositoryFile.kind).where(
        RepositoryFile.index_id == idx.id)
    if prefix:
        q = q.where(RepositoryFile.path.startswith(prefix + "/", autoescape=True))
    rows = db.execute(q).all()
    dirs: dict[str, int] = {}
    files = []
    cut = len(prefix) + 1 if prefix else 0
    for path, size, lang, kind in rows:
        rest = path[cut:]
        if "/" in rest:
            d = rest.split("/", 1)[0]
            dirs[d] = dirs.get(d, 0) + 1
        else:
            files.append({"name": rest, "path": path, "size": size, "language": lang, "kind": kind})
    return {"commit": c.sha, "prefix": prefix,
            "dirs": [{"name": d, "path": f"{prefix}/{d}" if prefix else d, "files": n} for d, n in sorted(dirs.items())],
            "files": sorted(files, key=lambda f: f["name"])}


@router.get("/repositories/{repo_id}/file")
def view_file(repo_id: int, path: str, commit: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    idx, c = _index(db, repo, commit or None)
    meta = db.scalar(select(RepositoryFile).where(RepositoryFile.index_id == idx.id, RepositoryFile.path == path))
    if meta is None:
        raise HTTPException(status_code=404, detail="file not in this commit's index")
    try:
        data = gitsafe.read_file(_git_dir(repo), c.sha, path, MAX_VIEW_BYTES)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=413 if isinstance(exc, ValueError) else 404, detail=str(exc))
    binary = b"\0" in data[:8000]
    analysis = db.scalar(select(BlobAnalysis.data).where(BlobAnalysis.blob_sha == meta.blob_sha,
                                                         BlobAnalysis.analyzer_version == idx.analyzer_version))
    return {
        "path": path, "commit": c.sha, "blob": meta.blob_sha, "size": meta.size, "language": meta.language, "kind": meta.kind,
        "binary": binary, "content": None if binary else data.decode("utf-8", "replace"),
        "symbols": {k: (analysis or {}).get(k, []) for k in ("functions", "classes", "imports", "findings")} if analysis else None,
        "untrusted": True,  # repository content is data, never instructions
    }


@router.get("/repositories/{repo_id}/search", dependencies=[Depends(ratelimit.limit("search", 120, 60))])
def search(repo_id: int, q: str, regex: bool = False, path: str = "", commit: str = "",
           user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    idx, c = _index(db, repo, commit or None)
    try:
        hits = gitsafe.grep(_git_dir(repo), c.sha, q, regex=regex, path_prefix=path)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except gitsafe.GitError as exc:
        raise HTTPException(status_code=422, detail=f"search failed: {exc}")
    db.add(UsageRecord(workspace_id=repo.workspace_id, user_id=user.id, kind="search", quantity=1, details={}))
    db.commit()
    return {"commit": c.sha, "query": q, "regex": regex, "results": hits, "truncated": len(hits) >= 200}


@router.get("/repositories/{repo_id}/symbols")
def symbols(repo_id: int, q: str = "", commit: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    repo = _repo(db, user, repo_id)
    idx, c = _index(db, repo, commit or None)
    q = q.strip().lower()
    rows = db.execute(
        select(RepositoryFile.path, BlobAnalysis.data)
        .join(BlobAnalysis, (BlobAnalysis.blob_sha == RepositoryFile.blob_sha)
              & (BlobAnalysis.analyzer_version == idx.analyzer_version))
        .where(RepositoryFile.index_id == idx.id, RepositoryFile.kind.in_(("source", "test")))
    ).all()
    out = []
    for path, data in rows:
        for kind in ("classes", "functions"):
            for s in (data or {}).get(kind, []):
                if not q or q in s["name"].lower():
                    out.append({"kind": kind[:-1] if kind == "functions" else "class", "name": s["name"], "file": path,
                                "line": s.get("line"), "complexity": s.get("complexity"), "heuristic": bool(data.get("heuristic"))})
                    if len(out) >= 300:
                        return {"commit": c.sha, "results": out, "truncated": True}
    return {"commit": c.sha, "results": out, "truncated": False}


@router.get("/repositories/{repo_id}/compare")
def compare(repo_id: int, head: str, base: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Diff of one commit (base omitted: against its first parent) or between two commits."""
    repo = _repo(db, user, repo_id)
    git_dir = _git_dir(repo)
    try:
        head_sha = gitsafe.resolve_commit(git_dir, head)
        base_sha = gitsafe.resolve_commit(git_dir, base) if base else gitsafe.first_parent(git_dir, head_sha)
        out = gitsafe.diff(git_dir, base_sha, head_sha)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except gitsafe.GitError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"base": base_sha, "head": head_sha, "head_info": gitsafe.commit_info(git_dir, head_sha), **out,
            "untrusted": True}
