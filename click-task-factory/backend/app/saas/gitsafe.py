"""Git access for imported repositories, without ever executing repository code.

Repositories are stored as **bare** clones: there is no working tree, so no
checkout filters, hooks or build scripts can run. Files are read with
``git ls-tree`` / ``git cat-file`` / ``git grep`` at a pinned commit.
Every call uses argument lists (no shell), a timeout, and hardened config.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.saas import config as cfg

OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
REF_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<!\.lock)(?<!/)$")

HARDENING = [
    ("core.hooksPath", os.devnull),
    ("protocol.file.allow", "never"),
    ("protocol.ext.allow", "never"),
    ("submodule.recurse", "false"),
    ("transfer.fsckObjects", "true"),
    ("core.symlinks", "false"),
]


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class RepoRef:
    owner: str
    name: str
    clone_url: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


def local_repos_allowed() -> bool:
    """Tests may import from a local path; never in production."""
    return cfg.CONFIG.environment != "production" and os.environ.get("TASKFORGE_ALLOW_LOCAL_REPOS") == "1"


def parse_repo_url(url: str) -> RepoRef:
    """Accept only ``https://github.com/<owner>/<repo>`` (SSRF guard)."""
    url = (url or "").strip()
    if local_repos_allowed() and url.startswith("file://"):
        path = Path(url[7:])
        if not (path / "HEAD").exists() and not (path / ".git").exists():
            raise ValueError("local test repository not found")
        return RepoRef("local", path.name.removesuffix(".git") or "repo", url)
    base = cfg.CONFIG.github_web
    m = re.match(re.escape(base) + r"/([^/?#]+)/([^/?#]+?)(?:\.git)?/?$", url)
    if not m:
        raise ValueError(f"enter a repository URL of the form {base}/<owner>/<repo>")
    owner, name = m.group(1), m.group(2)
    if not OWNER_RE.match(owner) or not NAME_RE.match(name) or name in (".", ".."):
        raise ValueError("invalid GitHub owner or repository name")
    return RepoRef(owner, name, f"{base}/{owner}/{name}.git")


def _env(token: str | None = None, extra: list[tuple[str, str]] | None = None) -> dict:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_DIR", None)
    entries = list(HARDENING) + (extra or [])
    if local_repos_allowed():
        entries = [e for e in entries if e[0] != "protocol.file.allow"] + [("protocol.file.allow", "always")]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        entries.append((f"http.{cfg.CONFIG.github_web}/.extraheader", f"AUTHORIZATION: basic {basic}"))
    n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
    for i, (k, v) in enumerate(entries, start=n):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    env["GIT_CONFIG_COUNT"] = str(n + len(entries))
    return env


def _redact(text: str, token: str | None) -> str:
    if token:
        text = text.replace(token, "[redacted]")
        text = text.replace(base64.b64encode(f"x-access-token:{token}".encode()).decode(), "[redacted]")
    return text


def run_git(args: list[str], *, git_dir: Path | None = None, token: str | None = None, timeout: int = 120,
            input_bytes: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["git"] + (["--git-dir", str(git_dir)] if git_dir else []) + args
    try:
        proc = subprocess.run(cmd, env=_env(token), capture_output=True, timeout=timeout, input=input_bytes)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {args[0]} timed out after {timeout} s") from exc
    if check and proc.returncode != 0:
        err = _redact(proc.stderr.decode("utf-8", "replace"), token).strip()[-600:]
        raise GitError(f"git {args[0]} failed: {err}")
    return proc


def dir_size_mb(path: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / (1024 * 1024)


def storage_path_for(repo_id: int) -> Path:
    return cfg.CONFIG.repos_dir / f"{int(repo_id)}.git"


def clone_bare(url: str, dest: Path, token: str | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    try:
        run_git(["clone", "--bare", "--quiet", "--", url, str(dest)], token=token, timeout=cfg.CONFIG.clone_timeout_s)
        size = dir_size_mb(dest)
        if size > cfg.CONFIG.max_repo_mb:
            raise GitError(f"repository is {size:.0f} MB, above the {cfg.CONFIG.max_repo_mb} MB limit")
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def fetch(git_dir: Path, token: str | None = None) -> None:
    run_git(["fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/heads/*"], git_dir=git_dir, token=token,
            timeout=cfg.CONFIG.clone_timeout_s)


def default_branch(git_dir: Path) -> str:
    proc = run_git(["symbolic-ref", "--short", "HEAD"], git_dir=git_dir, check=False)
    return proc.stdout.decode().strip() if proc.returncode == 0 else ""


def branches(git_dir: Path) -> list[dict]:
    out = run_git(["for-each-ref", "refs/heads", "--format=%(refname:short)%09%(objectname)%09%(committerdate:iso-strict)"],
                  git_dir=git_dir).stdout.decode()
    rows = []
    for line in out.splitlines():
        name, sha, date = (line.split("\t") + ["", ""])[:3]
        rows.append({"name": name, "sha": sha, "date": date})
    return rows


def resolve_commit(git_dir: Path, ref: str) -> str:
    ref = (ref or "").strip()
    if not (SHA_RE.match(ref) or REF_RE.match(ref)):
        raise ValueError("invalid branch or commit")
    proc = run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}"], git_dir=git_dir, check=False)
    sha = proc.stdout.decode().strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"'{ref}' is not a branch or commit in this repository")
    return sha


def commit_info(git_dir: Path, sha: str) -> dict:
    out = run_git(["show", "-s", "--format=%H%x1f%an%x1f%aI%x1f%s", sha], git_dir=git_dir).stdout.decode()
    h, author, date, subject = (out.strip().split("\x1f") + ["", "", ""])[:4]
    return {"sha": h, "author": author, "date": date, "subject": subject}


def recent_commits(git_dir: Path, ref: str, n: int = 30) -> list[dict]:
    sha = resolve_commit(git_dir, ref)
    out = run_git(["log", f"-n{int(n)}", "--format=%H%x1f%an%x1f%aI%x1f%s", sha], git_dir=git_dir).stdout.decode()
    rows = []
    for line in out.splitlines():
        h, author, date, subject = (line.split("\x1f") + ["", "", ""])[:4]
        rows.append({"sha": h, "author": author, "date": date, "subject": subject})
    return rows


def ls_tree(git_dir: Path, sha: str) -> list[dict]:
    """All blobs at a commit: path, blob sha, size (symlinks and submodules skipped)."""
    out = run_git(["ls-tree", "-r", "-l", "-z", "--full-tree", sha], git_dir=git_dir, timeout=300).stdout
    entries = []
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, _, path = rec.partition(b"\t")
        mode, kind, blob, size = meta.decode().split()
        if kind != "blob" or mode == "120000":
            continue
        entries.append({"path": path.decode("utf-8", "replace"), "blob": blob, "size": int(size) if size.isdigit() else 0})
    return entries


class BlobReader:
    """One long-lived ``git cat-file --batch`` process for reading many blobs."""

    def __init__(self, git_dir: Path):
        self.proc = subprocess.Popen(
            ["git", "--git-dir", str(git_dir), "cat-file", "--batch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=_env(),
        )

    def read(self, blob: str) -> bytes | None:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(blob.encode() + b"\n")
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().decode().split()
        if len(header) < 3 or header[1] == "missing":
            return None
        size = int(header[2])
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)  # trailing newline
        return data

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def read_file(git_dir: Path, sha: str, path: str, max_bytes: int) -> bytes:
    if "\0" in path or path.startswith("-"):
        raise ValueError("invalid path")
    proc = run_git(["cat-file", "-s", f"{sha}:{path}"], git_dir=git_dir, check=False)
    if proc.returncode != 0:
        raise FileNotFoundError(path)
    if int(proc.stdout.decode().strip() or 0) > max_bytes:
        raise ValueError(f"file is larger than {max_bytes // 1024} KB")
    return run_git(["cat-file", "blob", f"{sha}:{path}"], git_dir=git_dir).stdout


def grep(git_dir: Path, sha: str, pattern: str, *, regex: bool = False, path_prefix: str = "",
         ignore_case: bool = True, max_results: int = 200) -> list[dict]:
    if not pattern or len(pattern) > 200 or "\0" in pattern:
        raise ValueError("search text must be 1–200 characters")
    args = ["grep", "-n", "-z", "-I", "--no-color", "--full-name", "-m", "20"]
    args += ["-E"] if regex else ["-F"]
    if ignore_case:
        args.append("-i")
    args += ["-e", pattern, sha, "--"]
    if path_prefix:
        if path_prefix.startswith((":", "-")) or ".." in path_prefix:
            raise ValueError("invalid path filter")
        args.append(path_prefix)
    proc = run_git(args, git_dir=git_dir, timeout=60, check=False)
    if proc.returncode not in (0, 1):
        raise GitError(proc.stderr.decode("utf-8", "replace")[-300:])
    results = []
    lead = f"{sha}:"
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        # -z: "<sha>:<path>\0<line>\0<text>" (paths may contain ':')
        parts = line.split("\0", 2)
        if len(parts) < 3 or not parts[0].startswith(lead):
            continue
        results.append({"path": parts[0][len(lead):], "line": int(parts[1]) if parts[1].isdigit() else 0,
                        "text": parts[2][:300]})
        if len(results) >= max_results:
            break
    return results


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def first_parent(git_dir: Path, sha: str) -> str:
    proc = run_git(["rev-parse", "--verify", "--quiet", "--end-of-options", f"{sha}^1"], git_dir=git_dir, check=False)
    out = proc.stdout.decode().strip()
    return out if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", out) else EMPTY_TREE


def diff(git_dir: Path, base: str, head: str, max_bytes: int = 1024 * 1024) -> dict:
    """Changed files and the unified patch between two resolved commits (or the empty tree).
    External diff drivers and textconv filters are disabled: repository attributes cannot run commands."""
    for v in (base, head):
        if not re.fullmatch(r"[0-9a-f]{40}", v):
            raise ValueError("diff needs resolved commit SHAs")
    common = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "-M"]
    stats = []
    for line in run_git(common + ["--numstat", "-z", base, head], git_dir=git_dir, timeout=120).stdout.decode(
            "utf-8", "replace").split("\0"):
        parts = line.split("\t")
        if len(parts) >= 3 and parts[2]:
            stats.append({"path": parts[2], "added": None if parts[0] == "-" else int(parts[0]),
                          "removed": None if parts[1] == "-" else int(parts[1]), "binary": parts[0] == "-"})
    patch = run_git(common + [base, head], git_dir=git_dir, timeout=120).stdout
    return {"files": stats, "patch": patch[:max_bytes].decode("utf-8", "replace"), "truncated": len(patch) > max_bytes,
            "patch_bytes": len(patch)}
