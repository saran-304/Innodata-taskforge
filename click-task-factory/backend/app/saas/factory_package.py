"""Harbor-format packages and JSON/Markdown evidence for generated tasks.

Package layout (same shape as the built-in Click packages in ``harbor-tasks/``)::

    task.toml  instruction.md  README.md  fail_to_pass.json  pass_to_pass.json
    environment/Dockerfile  environment/repo.tar.gz  environment/deps.tar.gz  environment/BASELINE.json
    tests/test.sh  tests/test_outputs.py  tests/grade.py  tests/feature_test_path.txt
    tests/fail_to_pass.json  tests/pass_to_pass.json
    solution/solve.sh  solution/solution.patch  solution/apply_patch.py
    evidence/validation.json  evidence/validation.md

The environment is the one the server validated in: the starting commit's files (``git archive``) and the
dependencies the sandbox installed (wheels only), on the same base image, with the same PYTHONPATH.
"""

from __future__ import annotations

import difflib
import io
import json
import shutil
import tarfile
import tempfile
import zipfile
from pathlib import Path

from app.saas import sandbox

ROOT = Path(__file__).resolve().parents[3]  # click-task-factory/
MAX_DEPS_IN_PACKAGE = 150_000_000

GRADE_PY = r'''"""Grade a DEVFACTORY verifier run from pytest's -rA summary. Standard library only."""
import argparse
import json
import re
from pathlib import Path

LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS) (\S.*?)(?: - .*)?$")


def statuses(text):
    out = {}
    start = text.rfind("short test summary info")
    for line in text[max(start, 0):].splitlines():
        m = LINE.match(line.strip())
        if m:
            out.setdefault(m.group(2).strip(), m.group(1).lower())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fail-to-pass", required=True)
    ap.add_argument("--pass-to-pass", required=True)
    ap.add_argument("--pytest-output", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    f2p = json.loads(Path(a.fail_to_pass).read_text())["tests"]
    p2p = json.loads(Path(a.pass_to_pass).read_text())["tests"]
    st = statuses(Path(a.pytest_output).read_text(errors="replace"))
    f2p_failed = [t for t in f2p if st.get(t) != "passed"]
    p2p_failed = [t for t in p2p if st.get(t) != "passed"]
    reward = 1 if f2p and not f2p_failed and not p2p_failed else 0
    summary = {"reward": reward,
               "fail_to_pass": {"total": len(f2p), "passed": len(f2p) - len(f2p_failed), "failed": f2p_failed},
               "pass_to_pass": {"total": len(p2p), "passed": len(p2p) - len(p2p_failed), "failed": p2p_failed[:200],
                                "failed_count": len(p2p_failed)}}
    out = Path(a.out_dir)
    (out / "grading.json").write_text(json.dumps(summary, indent=2))
    (out / "reward.txt").write_text(f"{reward}\n")
    print(f"fail_to_pass {summary['fail_to_pass']['passed']}/{len(f2p)} passed; "
          f"pass_to_pass {summary['pass_to_pass']['passed']}/{len(p2p)} passed; reward={reward}")


if __name__ == "__main__":
    main()
'''

TEST_SH = """#!/bin/bash
# DEVFACTORY verifier: the feature tests (fail_to_pass) and the repository's own suite (pass_to_pass)
# in one pytest run, exactly as the server validated them. Reward is 1 only if every listed test passes.
set -u
mkdir -p /logs/verifier
FEATURE="$(cat /tests/feature_test_path.txt)"
mkdir -p "/app/$(dirname "$FEATURE")"
cp /tests/test_outputs.py "/app/$FEATURE"
cd /app
python -m pytest -q -rA -p no:cacheprovider --color=no --continue-on-collection-errors \\
    > /logs/verifier/pytest-stdout.txt 2>&1
tail -n 15 /logs/verifier/pytest-stdout.txt
python /tests/grade.py --fail-to-pass /tests/fail_to_pass.json --pass-to-pass /tests/pass_to_pass.json \\
    --pytest-output /logs/verifier/pytest-stdout.txt --out-dir /logs/verifier
"""

SOLVE_SH = """#!/bin/bash
# Oracle: apply the reference implementation to the starting commit in /app.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
python "$HERE/apply_patch.py" "$HERE/solution.patch" /app --check
python "$HERE/apply_patch.py" "$HERE/solution.patch" /app
echo "Reference solution applied."
"""


def unified_patch(base_tree: Path, reference: dict[str, dict]) -> str:
    """A git-style patch from the starting commit to the reference (new and modified files)."""
    out = []
    for path in sorted(reference):
        new_text = reference[path]["data"].decode("utf-8")
        old_file = base_tree / path
        exists = reference[path].get("status") != "A" and old_file.is_file()
        old_text = old_file.read_text("utf-8") if exists else ""
        old, new = old_text.splitlines(keepends=True), new_text.splitlines(keepends=True)
        out.append(f"diff --git a/{path} b/{path}\n")
        if not exists:
            out.append("new file mode 100644\n")
        body = list(difflib.unified_diff(old, new, f"a/{path}" if exists else "/dev/null", f"b/{path}", n=3))
        for line in body:
            if line.startswith(("---", "+++")):
                out.append(line.rstrip("\n") + "\n")
                continue
            if line.endswith("\n"):
                out.append(line)
            else:
                out.append(line + "\n\\ No newline at end of file\n")
    return "".join(out)


def check_patch(base_tree: Path, reference: dict[str, dict], patch: str) -> None:
    """The patch must reproduce the reference byte for byte (with the applier shipped in the package)."""
    from taskforge import patchapply

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for path, f in reference.items():
            src = base_tree / path
            if f.get("status") != "A" and src.is_file():
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, root / path)
        patchapply.apply(patch, root)
        for path, f in reference.items():
            got = (root / path).read_bytes() if (root / path).is_file() else None
            if got != f["data"]:
                raise RuntimeError(f"the solution patch does not reproduce {path}")


def _tar_gz(src: Path, dest: Path, skip: tuple[str, ...] = ()) -> None:
    with tarfile.open(dest, "w:gz", compresslevel=6) as tf:
        for p in sorted(src.iterdir()):
            if p.name in skip:
                continue
            tf.add(p, p.name, filter=lambda i: None if "__pycache__" in i.name.split("/") else i)


def _toml_str(v: str) -> str:
    return json.dumps(str(v))


def instruction_md(spec: dict) -> str:
    lines = [f"# {spec['title']}", "", spec["problem_statement"], "", "## Requirements", ""]
    lines += [f"- {r}" for r in spec.get("requirements", [])]
    lines += ["", "## Acceptance criteria", ""]
    lines += [f"- **{a['id']}** {a['text']}" for a in spec.get("acceptance_criteria", [])]
    if spec.get("expected_behavior"):
        lines += ["", "## Expected behaviour", "", spec["expected_behavior"]]
    if spec.get("interface"):
        lines += ["", "## Interface", "", spec["interface"]]
    if spec.get("constraints"):
        lines += ["", "## Constraints", ""] + [f"- {c}" for c in spec["constraints"]]
    lines += ["", "## Environment", "",
              f"The repository ({spec.get('repository')}, commit `{spec.get('starting_commit', '')[:12]}`) is in `/app`. "
              "Its dependencies are installed. Do not modify the existing tests. There is no network access.", ""]
    return "\n".join(lines)


def build(tdir: Path, spec: dict, report: dict, base_tree: Path, baseline_run: dict) -> Path:
    from app.saas.factory_gen import load_task_reference_from_dir

    pkg = tdir / "package"
    shutil.rmtree(pkg, ignore_errors=True)
    for d in ("environment", "tests", "solution", "evidence"):
        (pkg / d).mkdir(parents=True)
    reference = load_task_reference_from_dir(tdir, spec)
    patch = (tdir / "source" / "reference.patch").read_text()
    check_patch(base_tree, reference, patch)
    feature = (tdir / "source" / "tests" / "feature_test.py").read_bytes()
    slug = tdir.name
    commit = spec.get("starting_commit", "")
    f2p, p2p = report.get("fail_to_pass", []), report.get("pass_to_pass", [])

    # environment: the validated starting commit + the sandbox's installed dependencies
    _tar_gz(base_tree, pkg / "environment" / "repo.tar.gz", skip=(".devfactory-tree",))
    scratch = tdir.parent.parent / "scratch"
    reqs = baseline_run.get("requirements") or sandbox.detect(base_tree).get("requirements", ["pytest"])
    deps_note = ""
    try:
        inst = sandbox.install_deps(scratch, reqs, lambda _m: None)
        deps = scratch / inst["deps_dir"]
        size = sum(p.stat().st_size for p in deps.rglob("*") if p.is_file())
        if size > MAX_DEPS_IN_PACKAGE:
            raise RuntimeError("too large")
        _tar_gz(deps, pkg / "environment" / "deps.tar.gz", skip=(".devfactory-installed.json",))
        deps_line = ("COPY deps.tar.gz /opt/devfactory/\n"
                     "RUN mkdir -p /opt/devfactory/deps && tar -xzf /opt/devfactory/deps.tar.gz -C /opt/devfactory/deps "
                     "&& rm /opt/devfactory/deps.tar.gz\n")
    except Exception as exc:  # noqa: BLE001 - fall back to installing at build time, and say so
        (pkg / "environment" / "requirements.txt").write_text("\n".join(reqs) + "\n")
        deps_line = ("COPY requirements.txt /opt/devfactory/\n"
                     "RUN pip install --only-binary=:all: --target /opt/devfactory/deps -r /opt/devfactory/requirements.txt\n")
        deps_note = f"Dependencies are installed at build time ({exc})."
    # the same package metadata the sandbox provided (sandbox.project_metadata): no build code is run
    meta = sandbox.project_metadata(base_tree)
    for rel, data in meta.items():
        (pkg / "environment" / "meta" / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkg / "environment" / "meta" / rel).write_bytes(data)
    meta_line = "COPY meta /opt/devfactory/meta\n" if meta else ""
    (pkg / "environment" / "BASELINE.json").write_text(json.dumps(
        {"repository": spec.get("repository"), "commit": commit, "requirements": reqs}, indent=1))
    (pkg / "environment" / "Dockerfile").write_text(
        f"# DEVFACTORY environment: {spec.get('repository')} @ {commit}\n"
        "# The starting commit's files and the dependencies the server validated with (wheels only).\n"
        f"FROM {sandbox.image()}\n"
        "ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1\n"
        "COPY repo.tar.gz BASELINE.json /opt/devfactory/\n"
        "RUN mkdir -p /app && tar -xzf /opt/devfactory/repo.tar.gz -C /app && rm /opt/devfactory/repo.tar.gz\n"
        + deps_line + meta_line +
        "ENV PYTHONPATH=/opt/devfactory/deps:/app:/app/src:/opt/devfactory/meta\n"
        "WORKDIR /app\n")

    # tests
    (pkg / "tests" / "test_outputs.py").write_bytes(feature)
    (pkg / "tests" / "feature_test_path.txt").write_text(spec["feature_test_file"] + "\n")
    (pkg / "tests" / "grade.py").write_text(GRADE_PY)
    (pkg / "tests" / "test.sh").write_text(TEST_SH)
    for where in (pkg, pkg / "tests"):
        (where / "fail_to_pass.json").write_text(json.dumps({"tests": f2p}, indent=1))
        (where / "pass_to_pass.json").write_text(json.dumps({"tests": p2p}, indent=0))

    # solution
    (pkg / "solution" / "solution.patch").write_text(patch)
    (pkg / "solution" / "solve.sh").write_text(SOLVE_SH)
    shutil.copy2(ROOT / "taskforge" / "patchapply.py", pkg / "solution" / "apply_patch.py")
    for f in (pkg / "tests" / "test.sh", pkg / "solution" / "solve.sh"):
        f.chmod(0o755)

    (pkg / "instruction.md").write_text(instruction_md(spec))
    tags = sorted(set(spec.get("tags", [])) | {spec.get("category", "feature"), "python", "devfactory"})
    (pkg / "task.toml").write_text(f'''schema_version = "1.4"
artifacts = ["/app"]

[task]
name = {_toml_str("devfactory/" + slug)}
version = "1.0.0"
description = {_toml_str(spec["title"] + ". Starting commit: " + str(spec.get("repository")) + " " + commit + ".")}
authors = []
keywords = {json.dumps(tags)}

[metadata]
author_name = "DEVFACTORY"
difficulty = {_toml_str(spec.get("difficulty", "medium"))}
category = "software_engineering"
tags = {json.dumps(tags)}
base_repository = {_toml_str(str(spec.get("repository")))}
base_commit = {_toml_str(commit)}
feature_category = {_toml_str(spec.get("category", "feature"))}
fail_to_pass_count = {len(f2p)}
pass_to_pass_count = {len(p2p)}
generated_by = "DEVFACTORY task factory (reference and tests proposed by an AI model, validated by the server)"

[verifier]
timeout_sec = 900.0
environment_mode = "separate"
collect = []

[agent]
timeout_sec = 1800.0

[environment]
network_mode = "no-network"
build_timeout_sec = 900.0
os = "linux"
''')
    evidence = evidence_json(spec, report)
    (pkg / "evidence" / "validation.json").write_text(json.dumps(evidence, indent=1, default=str))
    (pkg / "evidence" / "validation.md").write_text(evidence_markdown(spec, report))
    (pkg / "README.md").write_text(
        f"# {spec['title']}\n\nGenerated by DEVFACTORY from {spec.get('repository')} at `{commit}`.\n\n"
        f"- Category: {spec.get('category')} · difficulty: {spec.get('difficulty')}\n"
        f"- Feature tests (fail_to_pass): {len(f2p)} · regression tests (pass_to_pass): {len(p2p)}\n"
        f"- Validation: {'VALID' if report.get('valid') else 'NOT VALID'} on {report.get('validated_at')} "
        "(see evidence/validation.md)\n\n"
        "Layout: `instruction.md` (what the solver sees), `environment/` (starting commit and dependencies), "
        "`tests/` (verifier: feature tests + the repository's suite, graded from pytest's summary), "
        "`solution/` (reference implementation as a patch).\n\n"
        "The reference implementation and the feature tests were written by an AI model; every verdict in the "
        "evidence comes from DEVFACTORY's own sandbox runs (network disabled), not from the model.\n"
        + (f"\n{deps_note}\n" if deps_note else ""))
    return pkg


def evidence_json(spec: dict, report: dict) -> dict:
    return {"task": {k: spec.get(k) for k in ("title", "repository", "starting_commit", "category", "difficulty", "tags",
                                               "feature_test_file", "reference_files", "model")},
            "valid": report.get("valid"), "validated_at": report.get("validated_at"),
            "duration_s": report.get("duration_s"), "gates": report.get("gates"),
            "runs": {k: {kk: v.get(kk) for kk in ("status", "exit_code", "counts", "command", "duration_s", "image",
                                                   "limits", "network")} for k, v in (report.get("runs") or {}).items()},
            "fail_to_pass": report.get("fail_to_pass", []), "pass_to_pass_count": len(report.get("pass_to_pass", []))}


def _gate_line(name: str, label: str, g: dict) -> str:
    extra = ""
    if name == "nop" and g.get("detail"):
        extra = g["detail"]
    elif name == "oracle" and "feature_tests" in g:
        extra = f"{g['feature_tests']} feature tests, {len(g.get('failing', []))} failing"
    elif name == "regression" and "pass_to_pass" in g:
        extra = f"{g['pass_to_pass']} still passing, {g.get('broken_count', 0)} broken"
    elif name == "wrong_solutions" and "probes" in g:
        extra = f"{g.get('rejected', 0)} partial solution(s) rejected, {g.get('accepted', 0)} accepted"
    elif name == "duplicate":
        c = g.get("closest") or g.get("duplicate_of") or {}
        extra = f"closest: {c.get('slug', '—')} ({g.get('similarity', c.get('similarity', 0))})"
    elif g.get("reason"):
        extra = g["reason"]
    return f"| {label} | **{g.get('status', 'not_run')}** | {str(extra).replace('|', '/')} |"


def evidence_markdown(spec: dict, report: dict) -> str:
    from app.saas.factory_gen import GATE_LABELS, GATES

    g = report.get("gates") or {}
    lines = [f"# Validation evidence: {spec['title']}", "",
             f"- Repository: {spec.get('repository')} at `{spec.get('starting_commit')}`",
             f"- Result: **{'VALID' if report.get('valid') else 'NOT VALID'}** · validated {report.get('validated_at')} "
             f"in {report.get('duration_s')} s",
             "- Engine: DEVFACTORY sandbox (Docker, network disabled, read-only root, non-root user)", "",
             "| Check | Status | Detail |", "|---|---|---|"]
    lines += [_gate_line(n, GATE_LABELS[n], g.get(n, {})) for n in GATES]
    lines += ["", "## Server runs", "", "| Run | Status | Exit | Counts | Duration |", "|---|---|---|---|---|"]
    for k, r in (report.get("runs") or {}).items():
        counts = ", ".join(f"{v} {kk}" for kk, v in (r.get("counts") or {}).items())
        lines.append(f"| {k} | {r.get('status')} | {r.get('exit_code')} | {counts} | {r.get('duration_s')} s |")
    probes = (g.get("wrong_solutions") or {}).get("probes") or []
    if probes:
        lines += ["", "## Wrong-solution probes", ""]
        lines += [f"- {p['description']}: **{p['result']}**" for p in probes]
    lines += ["", "## Feature tests (fail_to_pass)", ""] + [f"- `{t}`" for t in report.get("fail_to_pass", [])]
    lines += ["", f"Regression tests (pass_to_pass): {len(report.get('pass_to_pass', []))}", ""]
    lines += ["## Specification", "", instruction_md(spec)]
    return "\n".join(lines)


def zip_dir(src: Path, prefix: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src.rglob("*")):
            if p.is_file() and not p.is_symlink():
                zf.write(p, f"{prefix}/{p.relative_to(src).as_posix()}")
    return buf.getvalue()
