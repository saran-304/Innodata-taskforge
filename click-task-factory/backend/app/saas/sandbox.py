"""Isolated test runner for the AI Engineer's work trees.

Repository code never runs on the host. Tests run in a throw-away Docker container:

1. dependencies: ``pip install --only-binary=:all:`` (wheels only, so no package code runs during
   install) of the declared requirements plus pytest into a scratch directory. Network is on for
   this step only; nothing else is mounted, no secrets are passed.
2. tests: a copy of the work tree, ``--network none``, user ``nobody``, read-only root filesystem
   with a tmpfs, all capabilities dropped, no-new-privileges, CPU/memory/pid limits and a wall-clock
   timeout; the container is removed afterwards.

The command is fixed (``python -m pytest`` with validated selectors); there is no shell and the
model cannot supply one. Supported today: Python projects with pytest.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import tomllib
import uuid
from pathlib import Path

REQ_FILES = ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "requirements_dev.txt",
             "requirements_test.txt", "dev-requirements.txt", "test-requirements.txt")
REQ_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._ -]+\])?\s*([<>=!~][^;#]*)?(;[^#]*)?$")
SELECTOR_RE = re.compile(r"^[A-Za-z0-9_./-]+(::[A-Za-z0-9_\[\].-]+)*$")
OUTPUT_LIMIT = 60_000


def image() -> str:
    return os.environ.get("DEVFACTORY_SANDBOX_IMAGE", "python:3.12-slim")


def _limits() -> dict:
    return {"cpus": os.environ.get("DEVFACTORY_SANDBOX_CPUS", "1"), "memory": os.environ.get("DEVFACTORY_SANDBOX_MEMORY", "1g"),
            "pids": os.environ.get("DEVFACTORY_SANDBOX_PIDS", "256"),
            "timeout_s": int(os.environ.get("DEVFACTORY_SANDBOX_TIMEOUT_S", "600"))}


def available() -> tuple[bool, str]:
    if os.environ.get("DEVFACTORY_SANDBOX", "docker") != "docker":
        return False, "the test sandbox is disabled (DEVFACTORY_SANDBOX)"
    if shutil.which("docker") is None:
        return False, "Docker is not installed on this worker"
    try:
        proc = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False, "the Docker daemon did not answer"
    if proc.returncode != 0:
        return False, "the Docker daemon is not reachable from this worker"
    return True, f"Docker {proc.stdout.decode().strip()}"


def _requirements(work: Path) -> list[str]:
    reqs: list[str] = []
    for name in REQ_FILES:
        f = work / name
        if f.is_file() and f.stat().st_size < 200_000:
            for line in f.read_text("utf-8", "replace").splitlines():
                line = line.split(" #")[0].strip()
                if line and not line.startswith(("#", "-")) and REQ_RE.match(line):
                    reqs.append(line)
    pp = work / "pyproject.toml"
    if pp.is_file() and pp.stat().st_size < 500_000:
        try:
            data = tomllib.loads(pp.read_text("utf-8", "replace"))
        except tomllib.TOMLDecodeError:
            data = {}
        project = data.get("project", {}) if isinstance(data, dict) else {}
        reqs += [r for r in project.get("dependencies", []) if isinstance(r, str)]
        for extra in ("test", "tests", "testing", "dev"):
            reqs += [r for r in project.get("optional-dependencies", {}).get(extra, []) if isinstance(r, str)]
    clean = []
    for r in reqs:
        r = r.strip()
        if REQ_RE.match(r) and r not in clean:
            clean.append(r)
    return clean[:100] + ["pytest"]


def detect(work: Path) -> dict:
    tests = [p for p in work.rglob("*.py") if ".git" not in p.parts
             and (p.name.startswith("test_") or p.name.endswith("_test.py") or "tests" in p.parts)]
    if tests:
        return {"ecosystem": "python", "runner": "pytest", "requirements": _requirements(work)}
    if (work / "package.json").is_file():
        return {"ecosystem": "node", "runner": None, "reason": "Node.js test runs are not supported by the sandbox yet"}
    return {"ecosystem": "unknown", "runner": None, "reason": "no Python test files found"}


def validate_selectors(work: Path, selectors: list[str] | str | None) -> list[str]:
    if not selectors:
        return []
    items = selectors.split() if isinstance(selectors, str) else list(selectors)
    if len(items) > 10:
        raise ValueError("at most 10 test selectors")
    out = []
    for s in items:
        s = str(s).strip()
        if not SELECTOR_RE.match(s) or s.startswith(("-", "/")) or ".." in s:
            raise ValueError(f"invalid test selector {s!r}")
        if not (work / s.split("::")[0]).exists():
            raise ValueError(f"test path {s.split('::')[0]!r} does not exist")
        out.append(s)
    return out


def _docker(args: list[str], timeout: int, name: str) -> tuple[int, str, bool]:
    try:
        proc = subprocess.run(["docker", "run", "--rm", "--name", name] + args, capture_output=True, timeout=timeout)
        return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired as exc:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        partial = ((exc.stdout or b"") + (exc.stderr or b"")).decode("utf-8", "replace")
        return -1, partial, True


def _common(name_limits: dict) -> list[str]:
    return ["--cpus", name_limits["cpus"], "--memory", name_limits["memory"], "--pids-limit", name_limits["pids"],
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]


def install_deps(scratch: Path, reqs: list[str], log) -> dict:
    """Install wheels into scratch/deps (cached by requirement hash)."""
    lim = _limits()
    digest = hashlib.sha256(("\n".join(reqs) + image()).encode()).hexdigest()[:16]
    deps = scratch / f"deps-{digest}"
    marker = deps / ".devfactory-installed.json"
    if marker.exists():
        try:
            saved = json.loads(marker.read_text())
        except ValueError:
            saved = {}
        return {"status": "cached", "requirements": reqs, "failed": saved.get("failed", []), "deps_dir": deps.name}
    shutil.rmtree(deps, ignore_errors=True)
    deps.mkdir(parents=True)
    req_dir = scratch / "req"
    req_dir.mkdir(exist_ok=True)
    ca = os.environ.get("DEVFACTORY_SANDBOX_PIP_CA", "").strip()
    base = ["--network", "bridge", *_common(lim), "-v", f"{deps}:/deps", "-v", f"{req_dir}:/req:ro"]
    if ca and Path(ca).is_file():
        base += ["-v", f"{ca}:/etc/devfactory-ca.crt:ro", "-e", "PIP_CERT=/etc/devfactory-ca.crt"]
    pip = ["pip", "install", "--only-binary=:all:", "--no-cache-dir", "--disable-pip-version-check",
           "--root-user-action=ignore", "--target", "/deps", "-q"]

    def attempt(items: list[str]) -> tuple[int, str]:
        (req_dir / "requirements.txt").write_text("\n".join(items) + "\n")
        code, out, timed_out = _docker(base + [image(), *pip, "-r", "/req/requirements.txt"], lim["timeout_s"],
                                       f"df-deps-{uuid.uuid4().hex[:10]}")
        return (124 if timed_out else code), out

    log(f"sandbox: installing {len(reqs)} requirement(s) as wheels only")
    code, out = attempt(reqs)
    failed = []
    if code != 0:  # find which requirements have no usable wheel, keep the rest
        log("sandbox: batch install failed; retrying requirement by requirement")
        shutil.rmtree(deps, ignore_errors=True)
        deps.mkdir(parents=True)
        for r in reqs:
            c, o = attempt([r])
            if c != 0:
                failed.append({"requirement": r, "output": o[-800:]})
        out = "\n".join(f"{f['requirement']}: {f['output'][-300:]}" for f in failed)
    if not any(f["requirement"] == "pytest" for f in failed):  # never cache an unusable environment
        marker.write_text(json.dumps({"failed": failed}))
    return {"status": "partial" if failed else "installed", "requirements": reqs, "failed": failed,
            "output_tail": out[-4000:], "deps_dir": deps.name}


def run_tests(work: Path, scratch: Path, selectors: list[str] | str | None, log) -> dict:
    """Run the project's tests in the sandbox. Returns what actually happened; never a fabricated pass."""
    t0 = time.time()
    ok, why = available()
    if not ok:
        return {"status": "not_run", "reason": why}
    info = detect(work)
    if info["runner"] != "pytest":
        return {"status": "unsupported", "reason": info["reason"], "ecosystem": info["ecosystem"]}
    sel = validate_selectors(work, selectors)
    install = install_deps(scratch, info["requirements"], log)
    if any(f["requirement"] == "pytest" for f in install["failed"]):
        return {"status": "error", "reason": "pytest could not be installed in the sandbox (is the package index reachable "
                "from Docker? see DEVFACTORY_SANDBOX_PIP_CA)", "install": install, "image": image(), "limits": _limits(),
                "duration_s": round(time.time() - t0, 1)}
    deps = scratch / install["deps_dir"]
    run = scratch / "run"
    shutil.rmtree(run, ignore_errors=True)
    shutil.copytree(work, run, ignore=shutil.ignore_patterns(".git"), symlinks=True)
    run.chmod(0o777)
    for root, dirs, files in os.walk(run, followlinks=False):  # the container user (nobody) may write
        for d in dirs:
            if not (Path(root) / d).is_symlink():
                (Path(root) / d).chmod(0o777)
        for f in files:
            if not (Path(root) / f).is_symlink():
                (Path(root) / f).chmod(0o666)
    lim = _limits()
    cmd = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--color=no", *sel]
    args = ["--network", "none", *_common(lim), "--user", "65534:65534", "--read-only",
            "--tmpfs", "/tmp:rw,size=256m", "-v", f"{run}:/src", "-v", f"{deps}:/deps:ro", "-w", "/src",
            "-e", "PYTHONPATH=/deps:/src:/src/src", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/tmp",
            image(), *cmd]
    log(f"sandbox: {' '.join(cmd)} (network none, {lim['cpus']} CPU, {lim['memory']} memory, {lim['timeout_s']} s)")
    code, out, timed_out = _docker(args, lim["timeout_s"], f"df-test-{uuid.uuid4().hex[:10]}")
    shutil.rmtree(run, ignore_errors=True)
    counts = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)", out[-3000:])}
    if "error" in counts:
        counts["errors"] = counts.pop("error") + counts.get("errors", 0)
    reason = None
    if timed_out:
        status = "timeout"
    elif code == 0:
        status = "passed"
    elif code == 1 and re.search(r"No module named '?pytest'?", out[-2000:]):
        status, reason = "error", "pytest is not available in the sandbox"
    elif code == 1:
        status = "failed"
    elif code == 5:
        status = "no_tests"
    else:
        status = "error"
    return {"status": status, "reason": reason, "exit_code": code, "counts": counts, "command": " ".join(cmd), "selectors": sel,
            "output": out[-OUTPUT_LIMIT:], "truncated": len(out) > OUTPUT_LIMIT, "install": install,
            "image": image(), "limits": lim, "network": "none", "duration_s": round(time.time() - t0, 1)}
