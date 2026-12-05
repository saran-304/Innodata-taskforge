"""Module E - Test classifier.

Runs the package's verifier script inside the package's own Docker image
(network disabled) twice: on the untouched baseline and after the oracle
patch. fail_to_pass and pass_to_pass are derived from the CTRF reports.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from taskforge.config import Settings


def _load_grader():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "taskforge_grade", Path(__file__).parent / "templates" / "grade.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GRADER = _load_grader()


class DockerError(RuntimeError):
    pass


def image_tag(package: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    for f in sorted((package / "environment").rglob("*")):
        if f.is_file():
            h.update(f.relative_to(package).as_posix().encode())
            h.update(f.read_bytes())
    return f"taskforge/{package.name}:{h.hexdigest()[:12]}"


def build_image(package: Path, settings: Settings) -> str:
    tag = image_tag(package)
    present = subprocess.run([settings.docker_bin, "image", "inspect", tag], capture_output=True)
    if present.returncode == 0:
        return tag
    proc = subprocess.run(
        [settings.docker_bin, "build", "-q", "-t", tag, str(package / "environment")],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise DockerError(f"docker build failed for {package.name}:\n{proc.stderr[-3000:]}")
    return tag


def _run(tag: str, package: Path, out: Path, oracle: bool, settings: Settings) -> dict:
    tests = Path(tempfile.mkdtemp(prefix="tf-tests-"))
    shutil.copytree(package / "tests", tests, dirs_exist_ok=True)
    for name in ("fail_to_pass.json", "pass_to_pass.json"):
        (tests / name).write_text('{"tests": []}')
    out.mkdir(parents=True, exist_ok=True)
    script = ("bash /solution/solve.sh && " if oracle else "") + "bash /tests/test.sh"
    cmd = [
        settings.docker_bin, "run", "--rm", "--network", "none",
        "-v", f"{tests}:/tests:ro",
        "-v", f"{package / 'solution'}:/solution:ro",
        "-v", f"{out}:/logs/verifier",
        tag, "bash", "-c", script,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    (out / "container-output.txt").write_text(proc.stdout + proc.stderr)
    shutil.rmtree(tests, ignore_errors=True)
    result = {"exit_code": proc.returncode}
    for kind in ("feature", "regression"):
        result[kind] = GRADER.load_statuses(out / f"{kind}_junit.xml")
    return result


def feature_test_names(test_file: Path) -> list[str]:
    tree = ast.parse(test_file.read_text())
    return [
        n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
    ]


def trivial_tests(test_file: Path) -> list[str]:
    """Test functions with no assert / pytest.raises / pytest.fail at all."""
    tree = ast.parse(test_file.read_text())
    bad = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            has_check = False
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assert):
                    has_check = True
                elif isinstance(sub, ast.Attribute) and sub.attr in {"raises", "fail"}:
                    has_check = True
                elif isinstance(sub, ast.Raise):
                    has_check = True
            if not has_check:
                bad.append(node.name)
    return bad


def classify(package: Path, settings: Settings, run_dir: Path) -> dict:
    tag = build_image(package, settings)
    base = _run(tag, package, run_dir / "baseline", oracle=False, settings=settings)
    orac = _run(tag, package, run_dir / "oracle", oracle=True, settings=settings)

    report = {"image": tag, "run_dir": str(run_dir), "environment_errors": []}
    for label, res in (("baseline", base), ("oracle", orac)):
        if res["feature"] is None or res["regression"] is None:
            report["environment_errors"].append(
                f"{label}: missing JUnit report (exit {res['exit_code']}); see {run_dir / label / 'container-output.txt'}"
            )
    if report["environment_errors"]:
        report["ok"] = False
        return report

    # The reference run defines the real feature tests. A collection error on the
    # baseline (e.g. ImportError of a new module) shows up as a pseudo test that is
    # not a feature test; any collection error with the reference stays visible.
    feature_all = sorted(orac["feature"])
    report["baseline_collection_errors"] = sorted(set(base["feature"]) - set(orac["feature"]))
    f2p = sorted(t for t in feature_all if base["feature"].get(t) != "passed" and orac["feature"].get(t) == "passed")
    feature_pass_on_baseline = sorted(t for t in feature_all if base["feature"].get(t) == "passed")
    feature_fail_on_oracle = sorted(t for t in feature_all if orac["feature"].get(t) != "passed")

    reg_base_pass = {t for t, s in base["regression"].items() if s == "passed"}
    reg_orac_pass = {t for t, s in orac["regression"].items() if s == "passed"}
    p2p = sorted(reg_base_pass & reg_orac_pass)
    broken_by_reference = sorted(reg_base_pass - reg_orac_pass)

    def counts(d):
        c: dict[str, int] = {}
        for s in d.values():
            c[s] = c.get(s, 0) + 1
        return c

    report.update(
        ok=True,
        fail_to_pass=f2p,
        pass_to_pass=p2p,
        feature_tests_total=len(feature_all),
        feature_tests_passing_on_baseline=feature_pass_on_baseline,
        feature_tests_failing_with_reference=feature_fail_on_oracle,
        regression_broken_by_reference=broken_by_reference,
        baseline_counts={"feature": counts(base["feature"]), "regression": counts(base["regression"])},
        oracle_counts={"feature": counts(orac["feature"]), "regression": counts(orac["regression"])},
        source_test_functions=feature_test_names(package / "tests" / "test_outputs.py"),
        trivial_tests=trivial_tests(package / "tests" / "test_outputs.py"),
    )
    return report
