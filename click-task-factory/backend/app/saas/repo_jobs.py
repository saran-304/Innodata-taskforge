"""Background job handlers: import (bare clone), fetch, and index a commit."""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import delete, select

from app.saas import config as cfg
from app.saas import gitsafe, indexer, security
from app.saas.db import session_scope
from app.saas.jobs import handler
from app.saas.models import (
    BlobAnalysis,
    ConnectedRepository,
    GithubConnection,
    Job,
    RepositoryCommit,
    RepositoryFile,
    RepositoryIndex,
    UsageRecord,
    utcnow,
)

SKIP_ANALYSIS_DIRS = ("node_modules/", "dist/", "build/", "vendor/", "third_party/", ".venv/", "venv/", "site-packages/")
MAX_FILES = int(os.environ.get("TASKFORGE_MAX_INDEX_FILES", "20000"))


def repo_token(db, repo: ConnectedRepository) -> str | None:
    """Credentials for private repositories only: a GitHub App installation token when the
    repository came through an installation, otherwise the importing user's OAuth token."""
    if repo.source != "github" or repo.visibility != "private":
        return None
    if repo.installation_id:
        from app.saas import github_app
        from app.saas.models import GithubInstallation

        inst = db.get(GithubInstallation, repo.installation_id)
        if inst is None:
            raise RuntimeError("the GitHub installation for this repository was unlinked")
        return github_app.installation_token(db, inst)
    if not repo.added_by:
        return None
    conn = db.scalar(select(GithubConnection).where(GithubConnection.user_id == repo.added_by))
    return security.decrypt(conn.token_encrypted) if conn else None


def git_dir_of(repo: ConnectedRepository) -> Path:
    path = Path(repo.storage_path)
    root = cfg.CONFIG.repos_dir.resolve()
    if not repo.storage_path or root not in path.resolve().parents:
        raise RuntimeError("repository has no local mirror")
    return path


def record_commit(db, repo: ConnectedRepository, sha: str, branch: str = "", pinned: bool = False) -> RepositoryCommit:
    row = db.scalar(select(RepositoryCommit).where(RepositoryCommit.repository_id == repo.id, RepositoryCommit.sha == sha))
    info = gitsafe.commit_info(git_dir_of(repo), sha)
    if row is None:
        row = RepositoryCommit(repository_id=repo.id, sha=sha)
        db.add(row)
    from datetime import datetime

    row.branch = branch or row.branch
    row.subject, row.author = info["subject"][:300], info["author"][:200]
    try:
        row.committed_at = datetime.fromisoformat(info["date"]) if info["date"] else None
    except ValueError:
        row.committed_at = None
    row.pinned = row.pinned or pinned
    db.flush()
    return row


def _should_analyze(f: dict) -> bool:
    if f["size"] > cfg.CONFIG.max_index_file_kb * 1024:
        return False
    if any(seg in f["path"] for seg in SKIP_ANALYSIS_DIRS):
        return False
    return f["language"] in indexer.CODE_LANGS or indexer.is_manifest(f["path"])


def index_commit(repository_id: int, commit_id: int, log) -> dict:
    with session_scope() as db:
        repo = db.get(ConnectedRepository, repository_id)
        commit = db.get(RepositoryCommit, commit_id)
        if repo is None or commit is None or commit.repository_id != repo.id:
            raise RuntimeError("repository or commit not found")
        idx = db.scalar(select(RepositoryIndex).where(RepositoryIndex.commit_id == commit.id))
        if idx is not None and idx.status == "ready" and idx.analyzer_version == indexer.ANALYZER_VERSION:
            log(f"commit {commit.sha[:12]} is already indexed (analyzer v{idx.analyzer_version})")
            return {"index_id": idx.id, "skipped": True}
        if idx is None:
            idx = RepositoryIndex(repository_id=repo.id, commit_id=commit.id)
            db.add(idx)
        idx.status, idx.started_at, idx.error = "running", utcnow(), ""
        db.flush()
        idx_id, sha, git_dir, ws_id = idx.id, commit.sha, git_dir_of(repo), repo.workspace_id

    try:
        entries = gitsafe.ls_tree(git_dir, sha)
        truncated = len(entries) > MAX_FILES
        entries = entries[:MAX_FILES]
        files = []
        for e in entries:
            lang = indexer.language_of(e["path"])
            files.append({"path": e["path"], "blob": e["blob"], "size": e["size"], "language": lang,
                          "kind": indexer.kind_of(e["path"], lang)})
        log(f"{len(files)} files at {sha[:12]}" + (f" (truncated at {MAX_FILES})" if truncated else ""))

        wanted = {f["blob"]: f for f in files if _should_analyze(f)}
        analyses: dict[str, dict] = {}
        with session_scope() as db:
            blobs = list(wanted)
            for i in range(0, len(blobs), 500):
                for row in db.scalars(select(BlobAnalysis).where(
                        BlobAnalysis.blob_sha.in_(blobs[i:i + 500]), BlobAnalysis.analyzer_version == indexer.ANALYZER_VERSION)):
                    analyses[row.blob_sha] = row.data
        reused = len(analyses)
        missing = [b for b in wanted if b not in analyses]
        log(f"{len(wanted)} files to analyse: {reused} reused from earlier commits, {len(missing)} new")

        manifests: dict[str, str] = {}
        manifest_files = [f for f in files if indexer.is_manifest(f["path"]) and f["size"] <= 512 * 1024]
        new_rows = []
        with gitsafe.BlobReader(git_dir) as reader:
            for n, blob in enumerate(missing, 1):
                f = wanted[blob]
                data = reader.read(blob) or b""
                a = indexer.analyze_blob(f["path"], f["language"], data)
                analyses[blob] = a
                new_rows.append(BlobAnalysis(blob_sha=blob, analyzer_version=indexer.ANALYZER_VERSION,
                                             language=f["language"], lines=a.get("lines", 0), data=a))
                if n % 500 == 0:
                    log(f"analysed {n}/{len(missing)}")
            for f in manifest_files:
                data = reader.read(f["blob"]) or b""
                manifests[f["path"]] = data.decode("utf-8", "replace")

        summary = indexer.summarize(files, analyses, manifests)
        summary["truncated"] = truncated
        with session_scope() as db:
            existing = {r for r in db.scalars(select(BlobAnalysis.blob_sha).where(
                BlobAnalysis.blob_sha.in_([r.blob_sha for r in new_rows][:30000]),
                BlobAnalysis.analyzer_version == indexer.ANALYZER_VERSION))}
            db.add_all([r for r in new_rows if r.blob_sha not in existing])
            db.execute(delete(RepositoryFile).where(RepositoryFile.index_id == idx_id))
            db.add_all([RepositoryFile(index_id=idx_id, path=f["path"][:1000], blob_sha=f["blob"], size=f["size"],
                                       language=f["language"], kind=f["kind"]) for f in files])
            idx = db.get(RepositoryIndex, idx_id)
            idx.status, idx.finished_at = "ready", utcnow()
            idx.analyzer_version = indexer.ANALYZER_VERSION
            idx.files_total, idx.files_analyzed, idx.blobs_reused = len(files), len(wanted), reused
            idx.summary = summary
            db.add(UsageRecord(workspace_id=ws_id, kind="index", quantity=1, details={"index_id": idx_id, "files": len(files)}))
        log(f"index ready: {summary['symbols']} symbols, {len(summary['dependencies'])} dependencies, "
            f"{summary['risks']['counts']} risk findings")
        return {"index_id": idx_id, "files": len(files), "analysed": len(wanted), "reused": reused}
    except Exception as exc:
        with session_scope() as db:
            idx = db.get(RepositoryIndex, idx_id)
            if idx:
                idx.status, idx.error, idx.finished_at = "error", f"{type(exc).__name__}: {exc}"[:500], utcnow()
        raise


def _ensure_index_row(repository_id: int, commit_id: int) -> None:
    with session_scope() as db:
        if db.scalar(select(RepositoryIndex.id).where(RepositoryIndex.commit_id == commit_id)) is None:
            db.add(RepositoryIndex(repository_id=repository_id, commit_id=commit_id, status="queued"))


@handler("repo.import")
def import_repository(job: Job, log) -> dict:
    repo_id = int(job.params["repository_id"])
    ref = job.params.get("ref") or ""
    with session_scope() as db:
        repo = db.get(ConnectedRepository, repo_id)
        if repo is None:
            raise RuntimeError("repository was removed")
        repo.status, repo.error = "cloning", ""
        url, token = repo.clone_url, repo_token(db, repo)
        dest = gitsafe.storage_path_for(repo.id)
    log(f"cloning {url} (bare, no checkout)")
    try:
        gitsafe.clone_bare(url, dest, token)
    except Exception as exc:
        with session_scope() as db:
            repo = db.get(ConnectedRepository, repo_id)
            repo.status, repo.error = "error", str(exc)[:500]
        raise
    size_kb = int(gitsafe.dir_size_mb(dest) * 1024)
    branch = gitsafe.default_branch(dest)
    log(f"cloned: {size_kb} KB, default branch '{branch}'")
    with session_scope() as db:
        repo = db.get(ConnectedRepository, repo_id)
        repo.storage_path, repo.size_kb, repo.default_branch = str(dest), size_kb, branch
        repo.status, repo.last_fetched_at = "ready", utcnow()
        target = ref or branch
        sha = gitsafe.resolve_commit(dest, target)
        commit = record_commit(db, repo, sha, branch="" if gitsafe.SHA_RE.match(target) else target,
                               pinned=bool(gitsafe.SHA_RE.match(target)))
        db.add(UsageRecord(workspace_id=repo.workspace_id, user_id=job.user_id, kind="repo_import", quantity=1,
                           details={"repository_id": repo_id}))
        commit_id = commit.id
    _ensure_index_row(repo_id, commit_id)
    log(f"indexing {sha[:12]}")
    result = index_commit(repo_id, commit_id, log)
    return {"repository_id": repo_id, "commit": sha, **result}


@handler("repo.fetch")
def fetch_repository(job: Job, log) -> dict:
    repo_id = int(job.params["repository_id"])
    with session_scope() as db:
        repo = db.get(ConnectedRepository, repo_id)
        git_dir, token = git_dir_of(repo), repo_token(db, repo)
    log("fetching branches")
    gitsafe.fetch(git_dir, token)
    with session_scope() as db:
        repo = db.get(ConnectedRepository, repo_id)
        repo.last_fetched_at = utcnow()
        repo.default_branch = gitsafe.default_branch(git_dir) or repo.default_branch
    names = [b["name"] for b in gitsafe.branches(git_dir)]
    log(f"{len(names)} branches")
    return {"repository_id": repo_id, "branches": len(names)}


@handler("repo.index")
def index_job(job: Job, log) -> dict:
    return index_commit(int(job.params["repository_id"]), int(job.params["commit_id"]), log)
