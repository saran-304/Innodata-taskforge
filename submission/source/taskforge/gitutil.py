"""Thin, explicit wrappers around git used for baseline verification and patches."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(repo: Path, *args: str, check: bool = True, input: bytes | None = None) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, input=input
    )
    if check and proc.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed ({proc.returncode}): "
            f"{proc.stderr.decode(errors='replace').strip()}"
        )
    return proc.stdout.decode(errors="replace").strip()


def ensure_baseline_clone(repo: Path, url: str, commit: str) -> Path:
    """Clone the repository if needed and make sure ``commit`` is present.

    The working tree is never modified: all later work happens in detached
    worktrees or in ``git archive`` output.
    """
    if not (repo / ".git").exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["git", "clone", "--quiet", url, str(repo)], capture_output=True
        )
        if proc.returncode != 0:
            raise GitError(f"clone of {url} failed: {proc.stderr.decode().strip()}")
    if git(repo, "cat-file", "-t", commit, check=False) != "commit":
        git(repo, "fetch", "--quiet", "origin", commit)
    return repo


def archive(repo: Path, commit: str, dest: Path) -> Path:
    """Write ``git archive`` of ``commit`` as a deterministic tar.gz."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = subprocess.run(
        ["git", "archive", "--format=tar", commit], cwd=repo, capture_output=True, check=True
    ).stdout
    import gzip
    import io

    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0) as gz:
        gz.write(data)
    dest.write_bytes(buf.getvalue())
    return dest


def tree_blob_hashes(repo: Path, commit: str) -> dict[str, str]:
    """Map path -> blob sha1 for every file in ``commit``."""
    out = git(repo, "ls-tree", "-r", "--full-tree", commit)
    result = {}
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, sha = meta.split()
        if kind == "blob":
            result[path] = sha
    return result


def blob_hash(data: bytes) -> str:
    import hashlib

    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Worktree:
    """Temporary detached worktree of the baseline commit."""

    def __init__(self, repo: Path, commit: str, path: Path):
        self.repo, self.commit, self.path = repo, commit, path

    def __enter__(self) -> Path:
        if self.path.exists():
            git(self.repo, "worktree", "remove", "--force", str(self.path), check=False)
            import shutil

            shutil.rmtree(self.path, ignore_errors=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "--quiet", "--detach", str(self.path), self.commit)
        return self.path

    def __exit__(self, *exc) -> None:
        git(self.repo, "worktree", "remove", "--force", str(self.path), check=False)
