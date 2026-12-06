"""Isolated test runner for the AI Engineer's work trees.

Repository code never runs on the host. Tests run in a throw-away Docker container:

1. dependencies: ``pip install --only-binary=:all:`` (wheels only, so no package code runs during
   install) of the declared requirements plus pytest into a scratch directory. Network is on for
   this step only; nothing else is mounted, no secrets are passed.
2. tests: a copy of the work tree streamed in as a tar archive on stdin (no bind mounts, so this works
   when the worker itself runs in a container and talks to the host's Docker), ``--network none``, user ``nobody``, read-only root filesystem
   with a tmpfs, all capabilities dropped, no-new-privileges, CPU/memory/pid limits and a wall-clock
   timeout; the container is removed afterwards.

The command is fixed (``python -m pytest`` with validated selectors); there is no shell and the
model cannot supply one. Supported today: Python projects with pytest.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import tomllib
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

REQ_FILES = ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "requirements_dev.txt",
             "requirements_test.txt", "dev-requirements.txt", "test-requirements.txt")
REQ_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._ -]+\])?\s*([<>=!~][^;#]*)?(;[^#]*)?$")
SELECTOR_RE = re.compile(r"^[A-Za-z0-9_./-]+(::[A-Za-z0-9_\[\].-]+)*$")
OUTPUT_LIMIT = 60_000
MAX_INPUT_BYTES = int(os.environ.get("DEVFACTORY_SANDBOX_MAX_INPUT_MB", "400")) * 1_000_000
MAX_DEPS_BYTES = 600_000_000


class SandboxError(Exception):
    pass


def vendored_wheels() -> Path | None:
    """Wheels shipped with the project (pytest and its dependencies), so test runs work without the index."""
    env = os.environ.get("DEVFACTORY_SANDBOX_WHEELS", "").strip()
    cand = Path(env) if env else Path(__file__).resolve().parents[3] / "vendor" / "wheels"
    return cand if cand.is_dir() and any(cand.glob("*.whl")) else None


def _wheels_digest() -> str:
    w = vendored_wheels()
    return ",".join(sorted(p.name for p in w.glob("*.whl"))) if w else ""


def clean_rel(rel: str) -> str:
    rel = str(rel).replace("\\", "/").strip("/")
    if not rel or rel.startswith("/") or any(part in ("", ".", "..", ".git") for part in rel.split("/")):
        raise SandboxError(f"invalid file path {rel!r}")
    return rel


def image() -> str:
    return os.environ.get("DEVFACTORY_SANDBOX_IMAGE", "python:3.12-slim")


def _limits() -> dict:
    return {"cpus": os.environ.get("DEVFACTORY_SANDBOX_CPUS", "1"), "memory": os.environ.get("DEVFACTORY_SANDBOX_MEMORY", "2g"),
            "pids": os.environ.get("DEVFACTORY_SANDBOX_PIDS", "256"), "tmpfs": os.environ.get("DEVFACTORY_SANDBOX_TMPFS", "1g"),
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


# With a separate job worker (Docker Compose: TASKFORGE_INPROCESS_WORKER=0) the tests run in the worker container,
# which is the one with Docker access. The worker writes what it sees to the shared data directory and the API
# process reads it, so the web container itself never needs the Docker socket.
STATUS_FILE = "worker-sandbox.json"
STATUS_MAX_AGE_S = 120


def _status_path() -> Path:
    from app.saas import config as cfg

    return Path(cfg.CONFIG.data_dir) / STATUS_FILE


def report_status(worker_id: str) -> None:
    """Called by a standalone worker: record whether its Docker sandbox works (atomic write)."""
    ok, why = available()
    path = _status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"available": ok, "detail": why, "worker": worker_id, "at": time.time()}))
    os.replace(tmp, path)


def status() -> tuple[bool, str]:
    """Sandbox availability as the process that runs the jobs sees it (for API routes)."""
    from app.saas import config as cfg

    ok, why = available()
    if ok or cfg.CONFIG.run_worker_in_process:
        return ok, why
    # this process has no Docker (the Compose web container); the jobs run in a separate worker
    try:
        rep = json.loads(_status_path().read_text())
        age = time.time() - float(rep["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return False, "no job worker has reported yet (start the worker: python -m app.saas.cli worker)"
    if age > STATUS_MAX_AGE_S:
        return False, f"the job worker has not reported for {int(age)} s (is it running?)"
    return bool(rep.get("available")), f"{rep.get('detail', '')} (reported by the job worker)"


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
        groups = data.get("dependency-groups", {}) if isinstance(data, dict) else {}  # PEP 735
        extras = project.get("optional-dependencies", {})
        sources = [x for x in (extras, groups) if isinstance(x, dict)]

        def pick(names):
            return [r for src in sources for n in names for r in (src.get(n) or []) if isinstance(r, str)]
        # test groups first; "dev" (often linters and release tools) only when there is no test group
        reqs += pick(("test", "tests", "testing")) or pick(("dev",))
    clean = []
    for r in reqs:
        r = r.strip()
        if REQ_RE.match(r) and r not in clean:
            clean.append(r)
    return clean[:100] + ([] if "pytest" in clean else ["pytest"])


NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+!_-]{0,63}$")


def project_metadata(work: Path) -> dict[str, bytes]:
    """Installed-package metadata for the repository's own project, as ``pip install .`` would create it.

    Many test suites ask for their package's version (``importlib.metadata.version("click")``). The sandbox puts
    the source on ``PYTHONPATH`` instead of installing it, because installing would run the project's build code.
    This writes only a ``<name>-<version>.dist-info/METADATA`` file from the static ``[project]`` table of
    ``pyproject.toml`` (untrusted: name and version must match strict patterns, else nothing is written).
    A dynamic version is recorded as ``0+devfactory``."""
    pp = work / "pyproject.toml"
    if not pp.is_file() or pp.stat().st_size > 500_000:
        return {}
    try:
        project = tomllib.loads(pp.read_text("utf-8", "replace")).get("project", {})
    except tomllib.TOMLDecodeError:
        return {}
    name = project.get("name") if isinstance(project, dict) else None
    version = project.get("version") if isinstance(project, dict) else None
    if not isinstance(version, str) or not VERSION_RE.match(version):
        version = "0+devfactory"
    if not isinstance(name, str) or not NAME_RE.match(name):
        return {}
    dist = f"{re.sub(r'[-_.]+', '_', name)}-{version}.dist-info"
    return {f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode(),
            f"{dist}/INSTALLER": b"devfactory\n"}


def detect(work: Path) -> dict:
    tests = [p for p in work.rglob("*.py") if ".git" not in p.parts
             and (p.name.startswith("test_") or p.name.endswith("_test.py") or "tests" in p.parts)]
    if tests:
        return {"ecosystem": "python", "runner": "pytest", "requirements": _requirements(work)}
    if (work / "package.json").is_file():
        return {"ecosystem": "node", "runner": None, "reason": "Node.js test runs are not supported by the sandbox yet"}
    return {"ecosystem": "unknown", "runner": None, "reason": "no Python test files found"}


def validate_selectors(work: Path, selectors: list[str] | str | None, extra: set | None = None) -> list[str]:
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
        if not (work / s.split("::")[0]).exists() and s.split("::")[0] not in (extra or set()):
            raise ValueError(f"test path {s.split('::')[0]!r} does not exist")
        out.append(s)
    return out


def _docker(args: list[str], timeout: int, name: str, stdin: Path | None = None) -> tuple[int, bytes, str, bool]:
    """docker run --rm; returns (exit code, stdout bytes, stderr text, timed out). Input is streamed from a file."""
    fh = open(stdin, "rb") if stdin else subprocess.DEVNULL
    try:
        proc = subprocess.run(["docker", "run", "--rm", "--name", name] + args, stdin=fh, capture_output=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired as exc:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        return -1, b"", (exc.stderr or b"").decode("utf-8", "replace"), True
    finally:
        if stdin:
            fh.close()


def _common(name_limits: dict) -> list[str]:
    return ["--cpus", name_limits["cpus"], "--memory", name_limits["memory"], "--pids-limit", name_limits["pids"],
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]


def install_deps(scratch: Path, reqs: list[str], log) -> dict:
    """Install wheels into scratch/deps-<hash> (cached by requirement hash).

    Nothing is bind-mounted: the requirement list, an optional CA bundle and the vendored wheels go into the
    container as a tar stream on stdin; the installed packages come back as a tar stream on stdout and are
    extracted with the ``data`` filter (no absolute paths, no links out of the directory, no device files).
    """
    lim = _limits()
    digest = hashlib.sha256(("\n".join(reqs) + image() + _wheels_digest()).encode()).hexdigest()[:16]
    deps = scratch / f"deps-{digest}"
    marker = deps / ".devfactory-installed.json"
    if marker.exists():
        try:
            saved = json.loads(marker.read_text())
        except ValueError:
            saved = {}
        return {"status": "cached", "requirements": reqs, "failed": saved.get("failed", []), "deps_dir": deps.name}
    scratch.mkdir(parents=True, exist_ok=True)
    ca = os.environ.get("DEVFACTORY_SANDBOX_PIP_CA", "").strip()
    ca_path = Path(ca) if ca and Path(ca).is_file() else None
    script = ('set -e; mkdir -p /tmp/in /tmp/deps; tar -x -C /tmp/in; '
              'if [ -f /tmp/in/ca.crt ]; then export PIP_CERT=/tmp/in/ca.crt; fi; '
              'pip install --only-binary=:all: --no-cache-dir --disable-pip-version-check --root-user-action=ignore '
              '--retries 1 --timeout 20 --find-links /tmp/in/wheels --target /tmp/deps -q -r /tmp/in/requirements.txt 1>&2; '
              'tar -c -C /tmp/deps .')
    args = ["-i", "--network", "bridge", *_common(lim), "--read-only", "--tmpfs", f"/tmp:rw,exec,size={lim['tmpfs']}",
            "-e", "HOME=/tmp", image(), "sh", "-c", script]

    def attempt(items: list[str]) -> tuple[int, bytes, str]:
        stream = scratch / f"deps-in-{uuid.uuid4().hex[:8]}.tar"
        with tarfile.open(stream, "w") as tf:
            _add_bytes(tf, "requirements.txt", ("\n".join(items) + "\n").encode())
            if ca_path:
                tf.add(ca_path, "ca.crt")
            wheels = vendored_wheels()
            _add_bytes(tf, "wheels/.keep", b"")
            if wheels:
                for w in sorted(wheels.glob("*.whl")):
                    tf.add(w, f"wheels/{w.name}")
        try:
            code, out, err, timed_out = _docker(args, lim["timeout_s"], f"df-deps-{uuid.uuid4().hex[:10]}", stream)
        finally:
            stream.unlink(missing_ok=True)
        return (124 if timed_out else code), out, err

    log(f"sandbox: installing {len(reqs)} requirement(s) as wheels only")
    shutil.rmtree(deps, ignore_errors=True)
    code, out, err = attempt(reqs)
    failed = []
    if code == 0:
        _extract(out, deps)
    else:  # find which requirements have no usable wheel, keep the rest
        log("sandbox: batch install failed; retrying requirement by requirement")
        good = []
        for r in reqs:
            c, _o, e = attempt([r])
            if c == 0:
                good.append(r)
            else:
                failed.append({"requirement": r, "output": e[-800:]})
        deps.mkdir(parents=True, exist_ok=True)
        if good:
            c, out, e = attempt(good)
            if c == 0:
                _extract(out, deps)
            else:
                failed += [{"requirement": r, "output": e[-800:]} for r in good]
        err = "\n".join(f"{f['requirement']}: {f['output'][-300:]}" for f in failed)
    deps.mkdir(parents=True, exist_ok=True)
    if not any(f["requirement"] == "pytest" for f in failed):  # never cache an unusable environment
        marker.write_text(json.dumps({"failed": failed}))
    return {"status": "partial" if failed else "installed", "requirements": reqs, "failed": failed,
            "output_tail": err[-4000:], "deps_dir": deps.name}


def _add_bytes(tf: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    tf.addfile(info, io.BytesIO(data))


def _extract(data: bytes, dest: Path) -> None:
    if len(data) > MAX_DEPS_BYTES:
        raise SandboxError("the installed dependencies are larger than the sandbox allows")
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
        tf.extractall(dest, filter="data")


def _work_tar(work: Path, deps: Path, dest: Path) -> int:
    """Pack the work tree (without .git) under src/ and the dependencies under deps/. Returns the size."""
    def skip_git(info: tarfile.TarInfo):
        parts = info.name.split("/")
        if ".git" in parts or "__pycache__" in parts:
            return None
        if not (info.isfile() or info.isdir() or info.issym()):
            return None  # no devices, fifos or hard links
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = (info.mode | 0o644) & 0o755 if info.isfile() else 0o755
        return info
    with tarfile.open(dest, "w") as tf:
        tf.add(work, "src", filter=skip_git)
        tf.add(deps, "deps", filter=skip_git)
    size = dest.stat().st_size
    if size > MAX_INPUT_BYTES:
        raise SandboxError(f"the work tree and dependencies are {size // 1_000_000} MB; the sandbox limit is "
                           f"{MAX_INPUT_BYTES // 1_000_000} MB")
    return size


def parse_junit(xml: bytes) -> list[dict]:
    """Per-test outcomes from pytest's JUnit XML (written by pytest inside the sandbox)."""
    if not xml.strip() or len(xml) > 8_000_000:
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    out = []
    for case in root.iter("testcase"):
        cls, name = case.get("classname", ""), case.get("name", "")
        path = cls.replace(".", "/")
        outcome, message = "passed", ""
        for child in case:
            if child.tag in ("failure", "error"):
                outcome, message = ("failed" if child.tag == "failure" else "error"), (child.get("message") or "")[:500]
                break
            if child.tag == "skipped":
                outcome, message = "skipped", (child.get("message") or "")[:300]
        out.append({"id": f"{cls}::{name}" if cls else name, "classname": cls, "name": name, "path_hint": path,
                    "outcome": outcome, "message": message, "time_s": float(case.get("time") or 0)})
    return out[:5000]


SUMMARY_RE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS) (\S.*?)(?: - (.*))?$")


def parse_summary(text: str) -> dict[str, dict]:
    """Per-test outcomes by node id from pytest's ``-rA`` short summary (``PASSED tests/test_x.py::test_a``)."""
    out: dict[str, dict] = {}
    start = text.rfind("short test summary info")
    for line in text[start if start >= 0 else 0:].splitlines():
        m = SUMMARY_RE.match(line.strip())
        if m and "::" in m.group(2) or (m and m.group(1) == "ERROR"):
            kind = {"PASSED": "passed", "FAILED": "failed", "ERROR": "error", "XFAIL": "xfailed", "XPASS": "xpassed"}[m.group(1)]
            out.setdefault(m.group(2).strip(), {"outcome": kind, "message": (m.group(3) or "")[:500]})
    return out


def merge_results(summary: dict[str, dict], junit: list[dict]) -> list[dict]:
    """Node ids from the summary, with durations from JUnit where the names match."""
    if not summary:
        return [{"nodeid": t["id"], "outcome": t["outcome"], "message": t["message"], "time_s": t["time_s"]} for t in junit]
    times = {}
    for t in junit:
        times.setdefault(t["name"], t["time_s"])
    return [{"nodeid": nid, "outcome": v["outcome"], "message": v["message"],
             "time_s": times.get(nid.split("::")[-1], 0.0)} for nid, v in summary.items()][:5000]


def run_tests(work: Path, scratch: Path, selectors: list[str] | str | None, log, extra_files: dict | None = None) -> dict:
    """Run the project's tests in the sandbox. Returns what actually happened; never a fabricated pass.

    ``extra_files`` (relative path -> bytes) are added to the copy of the work tree that goes into the
    container, for example a feature-test file, without touching ``work`` itself.
    """
    t0 = time.time()
    ok, why = available()
    if not ok:
        return {"status": "not_run", "reason": why}
    info = detect(work)
    if info["runner"] != "pytest" and not extra_files:
        return {"status": "unsupported", "reason": info["reason"], "ecosystem": info["ecosystem"]}
    if info["runner"] != "pytest":
        info = {"ecosystem": "python", "runner": "pytest", "requirements": _requirements(work)}
    sel = validate_selectors(work, selectors, extra=set(extra_files or {}))
    lim = _limits()
    try:
        install = install_deps(scratch, info["requirements"], log)
    except SandboxError as exc:
        return {"status": "error", "reason": str(exc), "image": image(), "limits": lim, "duration_s": round(time.time() - t0, 1)}
    if any(f["requirement"] == "pytest" for f in install["failed"]):
        return {"status": "error", "reason": "pytest could not be installed in the sandbox (is the package index reachable "
                "from Docker? see DEVFACTORY_SANDBOX_PIP_CA)", "install": install, "image": image(), "limits": lim,
                "duration_s": round(time.time() - t0, 1)}
    deps = scratch / install["deps_dir"]
    meta = project_metadata(work)
    stream = scratch / f"run-{uuid.uuid4().hex[:8]}.tar"
    try:
        _work_tar(work, deps, stream)
        if meta:
            with tarfile.open(stream, "a") as tf:
                for rel, data in meta.items():
                    _add_bytes(tf, "meta/" + rel, data)
        if extra_files:
            with tarfile.open(stream, "a") as tf:
                for rel, data in extra_files.items():
                    _add_bytes(tf, "src/" + clean_rel(rel), data)
    except SandboxError as exc:
        stream.unlink(missing_ok=True)
        return {"status": "error", "reason": str(exc), "image": image(), "limits": lim, "duration_s": round(time.time() - t0, 1)}
    junit = f"/tmp/df-{uuid.uuid4().hex}.xml"
    # --continue-on-collection-errors: one module that cannot be imported must not hide every other result
    cmd = ["python", "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", "--color=no", "--continue-on-collection-errors",
           f"--junitxml={junit}", "-o", "junit_family=xunit2", *sel]
    # the command is fixed; selectors are validated and passed as positional arguments, never interpolated
    script = ('mkdir -p /tmp/w && tar -x -C /tmp/w && cd /tmp/w/src && '
              f'python -m pytest -q -rA -p no:cacheprovider --color=no --continue-on-collection-errors --junitxml={junit} '
              f'-o junit_family=xunit2 "$@" 1>&2; '
              f'rc=$?; cat {junit} 2>/dev/null; exit $rc')
    args = ["-i", "--network", "none", *_common(lim), "--user", "65534:65534", "--read-only",
            "--tmpfs", f"/tmp:rw,exec,size={lim['tmpfs']}", "-w", "/tmp",
            "-e", "PYTHONPATH=/tmp/w/deps:/tmp/w/src:/tmp/w/src/src:/tmp/w/meta", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/tmp",
            image(), "sh", "-c", script, "sh", *sel]
    log(f"sandbox: {' '.join(cmd)} (network none, {lim['cpus']} CPU, {lim['memory']} memory, {lim['timeout_s']} s)")
    try:
        code, out_b, out, timed_out = _docker(args, lim["timeout_s"], f"df-test-{uuid.uuid4().hex[:10]}", stream)
    finally:
        stream.unlink(missing_ok=True)
    tests = merge_results(parse_summary(out[-2_000_000:]), parse_junit(out_b))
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
    return {"status": status, "reason": reason, "exit_code": code, "counts": counts, "tests": tests,
            "command": " ".join(cmd), "selectors": sel,
            "project_metadata": sorted({k.split("/")[0] for k in meta}), "output": out[-OUTPUT_LIMIT:], "truncated": len(out) > OUTPUT_LIMIT,
            "install": install, "image": image(), "limits": lim, "network": "none", "duration_s": round(time.time() - t0, 1)}
