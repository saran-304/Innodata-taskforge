"""Module D - Reference implementation engine.

Checks a reference patch against a clean worktree of the baseline commit:
it must apply with ``git apply``, touch only library source, compile, and
(non-blocking) pass ``ruff check`` when ruff is installed.
"""

from __future__ import annotations

import py_compile
import re
import shutil
import subprocess
from pathlib import Path

from taskforge.config import Settings
from taskforge.gitutil import Worktree, git

ALLOWED_PREFIXES = ("src/click/",)


def changed_files(patch_text: str) -> list[str]:
    files = []
    for m in re.finditer(r"^diff --git a/(\S+) b/(\S+)$", patch_text, flags=re.M):
        files.append(m.group(2))
    return files


def added_symbols(patch_text: str) -> list[str]:
    """Names of functions/classes/parameters introduced by added lines."""
    names = re.findall(r"^\+\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", patch_text, flags=re.M)
    return sorted(set(names))


def touched_symbols(patch_text: str) -> list[str]:
    """Enclosing definitions reported in hunk headers plus new definitions."""
    heads = re.findall(r"^@@[^@]*@@\s*(?:.*?\b(?:def|class)\s+([A-Za-z_]\w*))?", patch_text, flags=re.M)
    return sorted({h for h in heads if h} | set(added_symbols(patch_text)))


def check_reference(patch: Path, settings: Settings, slug: str) -> dict:
    text = patch.read_text(encoding="utf-8")
    files = changed_files(text)
    stats = {
        "added_lines": len(re.findall(r"^\+(?!\+\+)", text, flags=re.M)),
        "removed_lines": len(re.findall(r"^-(?!--)", text, flags=re.M)),
    }
    report = {
        "patch": str(patch),
        "files": files,
        "added_symbols": added_symbols(text),
        "touched_symbols": touched_symbols(text),
        **stats,
        "checks": {},
    }
    checks = report["checks"]
    unrelated = [f for f in files if not f.startswith(ALLOWED_PREFIXES)]
    checks["only_library_files"] = {"passed": not unrelated, "detail": unrelated or files}
    checks["non_empty"] = {"passed": bool(files) and stats["added_lines"] > 0}

    wt_path = settings.work_dir / "worktrees" / slug
    with Worktree(settings.baseline_repo, settings.baseline_commit, wt_path) as wt:
        head = git(wt, "rev-parse", "HEAD")
        checks["worktree_at_baseline"] = {"passed": head == settings.baseline_commit, "detail": head}
        proc = subprocess.run(["git", "apply", "--check", str(patch)], cwd=wt, capture_output=True, text=True)
        checks["git_apply_check"] = {"passed": proc.returncode == 0, "detail": proc.stderr.strip()}
        if proc.returncode == 0:
            subprocess.run(["git", "apply", str(patch)], cwd=wt, check=True)
            status = git(wt, "status", "--porcelain").splitlines()
            report["git_status_after_apply"] = status
            compile_errors = []
            for f in files:
                target = wt / f
                if target.suffix == ".py" and target.exists():
                    try:
                        py_compile.compile(str(target), doraise=True, cfile=str(settings.work_dir / "pyc.tmp"))
                    except py_compile.PyCompileError as exc:
                        compile_errors.append(str(exc))
            checks["syntax"] = {"passed": not compile_errors, "detail": compile_errors}
            ruff = shutil.which("ruff")
            if ruff:
                py_files = [f for f in files if f.endswith(".py")]
                r = subprocess.run([ruff, "check", "--no-fix", "--quiet", *py_files], cwd=wt, capture_output=True, text=True)
                checks["ruff_check"] = {
                    "passed": r.returncode == 0,
                    "blocking": False,
                    "detail": (r.stdout + r.stderr).strip()[-2000:],
                }
                f = subprocess.run([ruff, "format", "--check", *py_files], cwd=wt, capture_output=True, text=True)
                checks["ruff_format"] = {
                    "passed": f.returncode == 0,
                    "blocking": False,
                    "detail": (f.stdout + f.stderr).strip()[-2000:],
                }
            else:
                checks["ruff_check"] = {"passed": None, "blocking": False, "detail": "ruff not installed"}
    blocking = [k for k, v in checks.items() if v.get("blocking", True) and v["passed"] is False]
    report["passed"] = not blocking
    report["blocking_failures"] = blocking
    return report
