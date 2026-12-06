"""Task factory end to end: a real git repository, real indexing, the real google-genai SDK talking to a
scripted Gemini endpoint (only the network hop is simulated), and real Docker sandbox runs for every
validation gate. The scripted model first submits an incomplete task, then tests that already pass on
the starting commit; the server rejects both, and the repaired task passes every gate."""

from __future__ import annotations

import io
import json
import os
import subprocess
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from app.saas import config as cfg
from app.saas import factory_gen, factory_package, jobs, sandbox
from app.saas.db import session_scope
from app.saas.models import CodingTask, ValidationResult, ValidationRun
from tests_pipeline.fake_gemini import FakeGemini, call, calls, text

V1 = "/api/v1"
KEY = "AIzaSyTEST-not-a-real-key-0123456789abcdef"

BASE_CALC = '"""Tiny calculator."""\n\n\ndef add(a, b):\n    return a + b\n'
REF_CALC = ('"""Tiny calculator."""\n\n\ndef _check_bounds(low, high):\n    if low > high:\n'
            '        raise ValueError("low must not be greater than high")\n\n\ndef add(a, b):\n    return a + b\n\n\n'
            'def clamp(value, low, high):\n    """Limit value to the range [low, high]."""\n    _check_bounds(low, high)\n'
            '    return max(low, min(value, high))\n')
GOOD_TESTS = ('import pytest\n\nfrom calc import clamp\n\n\ndef test_inside_range():\n    assert clamp(5, 0, 10) == 5\n\n\n'
              'def test_below_range():\n    assert clamp(-3, 0, 10) == 0\n\n\ndef test_above_range():\n'
              '    assert clamp(42, 0, 10) == 10\n\n\ndef test_invalid_bounds():\n    with pytest.raises(ValueError):\n'
              '        clamp(1, 5, 0)\n')
WEAK_TESTS = ('from calc import add\n\n\ndef test_inside_range():\n    assert add(1, 1) == 2\n\n\n'
              'def test_below_range():\n    assert add(-1, 1) == 0\n\n\ndef test_above_range():\n    assert add(2, 2) == 4\n\n\n'
              'def test_invalid_bounds():\n    assert add(0, 0) == 0\n')
SPEC = dict(
    title="Add clamp() to calc",
    problem_statement="The calc module has no way to limit a number to a range. Add clamp(value, low, high) that "
                      "returns value limited to [low, high] and rejects inverted bounds.",
    requirements=["clamp(value, low, high) returns value when low <= value <= high",
                  "values outside the range are limited to the nearest bound",
                  "low > high raises ValueError"],
    acceptance_criteria=[{"id": "AC1", "text": "values inside the range are returned unchanged", "tests": ["test_inside_range"]},
                         {"id": "AC2", "text": "values outside are limited", "tests": ["test_below_range", "test_above_range"]},
                         {"id": "AC3", "text": "inverted bounds raise ValueError", "tests": ["test_invalid_bounds"]}],
    constraints=["standard library only"], expected_behavior="clamp(42, 0, 10) == 10",
    interface="calc.clamp(value, low, high) -> number", feature_test_file="tests/test_clamp.py",
    difficulty="easy", category="feature", tags=["math", "validation"])

needs_docker = pytest.mark.skipif(not sandbox.available()[0], reason="Docker is not available for the sandbox")


def _git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.test",
           "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.test"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def py_repo(tmp_path):
    root = tmp_path / "calc"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text(BASE_CALC)
    (root / "pyproject.toml").write_text('[project]\nname = "calc-demo"\nversion = "0.1.0"\n')
    (root / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "initial")
    return {"root": root, "url": f"file://{root}", "head": _git(root, "rev-parse", "HEAD")}


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_ALLOWED_MODELS", raising=False)
    monkeypatch.setenv("DEVFACTORY_AGENT_RATE_WAIT_S", "0")
    monkeypatch.setenv("DEVFACTORY_FACTORY_REPAIRS", "1")
    return FakeGemini().install(monkeypatch)


def _connect(u, fake):
    base = f"{V1}/workspaces/{u.ws}/ai/providers"
    assert u.put(f"{base}/gemini", json={"api_key": KEY, "model": "gemini-2.5-flash-lite"}).status_code == 200
    fake.push(text("ok"))
    assert u.post(f"{base}/gemini/test").json()["connected"] is True


def _import(u, url):
    r = u.post(f"{V1}/workspaces/{u.ws}/repositories", json={"url": url}).json()
    jobs.drain()
    return r["repository"]["id"]


def _run(u, path, body=None):
    r = u.post(path, json=body)
    assert r.status_code == 200, r.text
    jobs.drain(timeout_s=900)
    return u.get(f"{V1}/jobs/{r.json()['job_id']}").json()


def test_requires_environment_and_owner(account, fake, py_repo):
    u = account()
    repo_id = _import(u, py_repo["url"])
    s = u.post(f"{V1}/workspaces/{u.ws}/factory/sessions", json={"repository_id": repo_id})
    assert s.status_code == 200, s.text
    sid = s.json()["id"]
    assert s.json()["stage"] == "new" and len(s.json()["workflow"]) == 11
    # AI steps need the test environment first, and the AI Engineer routes do not see factory sessions
    assert u.post(f"{V1}/factory/sessions/{sid}/run/analyse").status_code == 409
    assert u.post(f"{V1}/factory/sessions/{sid}/generate", json={"candidate_ids": ["c1"]}).status_code == 409
    assert u.get(f"{V1}/agent/sessions/{sid}").status_code == 404
    assert all(x["id"] != sid for x in u.get(f"{V1}/workspaces/{u.ws}/agent/sessions").json()["sessions"])
    other = account()
    assert other.get(f"{V1}/factory/sessions/{sid}").status_code == 404
    assert fake.requests == []
    ov = u.get(f"{V1}/workspaces/{u.ws}/overview").json()
    assert ov["repositories"]["total"] == 1 and ov["tasks"]["total"] == 0 and ov["generation_sessions"] == 1


@needs_docker
def test_generate_validate_package_export(account, fake, py_repo):
    u = account()
    repo_id = _import(u, py_repo["url"])
    _connect(u, fake)
    sid = u.post(f"{V1}/workspaces/{u.ws}/factory/sessions", json={"repository_id": repo_id}).json()["id"]

    # step 2: the existing suite runs in the sandbox (no model call)
    n0 = len(fake.requests)
    job = _run(u, f"{V1}/factory/sessions/{sid}/run/environment")
    assert job["status"] == "succeeded", job
    s = u.get(f"{V1}/factory/sessions/{sid}").json()
    assert s["stage"] == "environment" and s["environment"]["usable"] is True
    assert s["environment"]["counts"] == {"passed": 1} and len(fake.requests) == n0

    # step 3: analysis (shared with the AI Engineer)
    fake.push(call("submit_analysis", summary="A tiny calculator.", architecture="one module",
                   findings=[{"title": "No range helpers", "category": "tech_debt", "severity": "low", "detail": "only add",
                              "evidence": [{"path": "calc.py", "line": 4}]}]))
    assert _run(u, f"{V1}/factory/sessions/{sid}/run/analyse")["status"] == "succeeded"

    # step 4: discovery; a candidate without real evidence and a near-duplicate are dropped
    cand = {"title": "Add clamp() to calc", "category": "feature", "summary": "Add clamp(value, low, high) limiting a "
            "number to a range, rejecting inverted bounds.", "motivation": "range checks are common",
            "testability": "pure function, pytest asserts", "difficulty": "easy", "evidence": [{"path": "calc.py"}]}
    fake.push(call("submit_task_candidates", candidates=[
        cand, {**cand, "title": "Add clamp() to calc module"},
        {**cand, "title": "Add a GUI", "summary": "A desktop interface for the calculator.", "evidence": [{"path": "gui.py"}]}]))
    job = _run(u, f"{V1}/factory/sessions/{sid}/run/discover")
    assert job["status"] == "succeeded", job
    s = u.get(f"{V1}/factory/sessions/{sid}").json()
    assert [c["title"] for c in s["candidates"]] == ["Add clamp() to calc"] and s["stage"] == "discovered"

    # step 6: generation. Attempt 1 forgets the test file (rejected at submit), then writes tests that already
    # pass on the starting commit (rejected by the NOP gate); the repair writes real feature tests.
    fake.push(call("read_file", path="calc.py"),
              call("write_file", path="calc.py", content=REF_CALC),
              call("submit_task", **SPEC),
              calls(("write_file", {"path": "tests/test_clamp.py", "content": WEAK_TESTS}),
                    ("write_file", {"path": "tests/test_calc.py", "content": "def test_add():\n    pass\n"})),
              call("submit_task", **SPEC),
              call("write_file", path="tests/test_calc.py",
                   content="from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"),
              call("submit_task", **SPEC),
              # repair round
              call("write_file", path="tests/test_clamp.py", content=GOOD_TESTS),
              call("run_tests", selectors=["tests/test_clamp.py"]),
              call("submit_task", **SPEC))
    job = _run(u, f"{V1}/factory/sessions/{sid}/generate", {"candidate_ids": ["c1"]})
    assert job["status"] == "succeeded", job
    assert job["result"]["valid"] == 1, job["result"]
    responses = json.dumps([r["json"] for r in fake.requests])
    assert "was not created in the work tree" in responses           # missing test file sent back to the model
    assert "existing tests and test helpers must not change" in responses
    assert "did NOT pass" in responses and "already pass on the starting commit" in responses  # NOP failure report

    s = u.get(f"{V1}/factory/sessions/{sid}").json()
    [t] = s["tasks"]
    assert t["status"] == "valid" and t["valid"] is True and t["has_package"] is True
    assert [a["valid"] for a in t["attempts"]] == [False, True]
    assert t["attempts"][0]["gates"]["nop"] == "failed"
    task = u.get(f"{V1}/tasks/{t['id']}").json()
    spec = task["spec"]
    assert task["source"] == "generated" and task["starting_commit"] == py_repo["head"]
    assert spec["feature_test_file"] == "tests/test_clamp.py"
    assert sorted(spec["fail_to_pass"]) == sorted(f"tests/test_clamp.py::{n}" for n in
                                                  ("test_inside_range", "test_below_range", "test_above_range",
                                                   "test_invalid_bounds"))
    assert spec["pass_to_pass_count"] == 1 and spec["reference_files"] == [{"path": "calc.py", "status": "M", "bytes": len(REF_CALC)}]
    v, rejected = task["validations"]  # newest first: the final attempt, then the rejected first attempt
    assert rejected["valid"] is False and rejected["details"]["kind"] == "attempt 1 (rejected)"
    assert rejected["details"]["gates"]["nop"]["status"] == "failed"
    assert v["details"]["kind"] == "generated"
    assert v["engine"] == "devfactory-sandbox" and v["valid"] is True and v["nop_reward"] == 0.0 and v["oracle_reward"] == 1.0
    gates = v["details"]["gates"]
    assert all(gates[g]["status"] == "passed" for g in factory_gen.GATES), gates
    assert gates["wrong_solutions"]["rejected"] >= 2 and gates["wrong_solutions"]["accepted"] == 0

    # files, package, exports
    files = u.get(f"{V1}/tasks/{t['id']}/files").json()
    assert "+def clamp(value, low, high):" in files["reference_patch"] and files["feature_tests"] == GOOD_TESTS
    for f in ("task.toml", "instruction.md", "README.md", "environment/Dockerfile", "environment/repo.tar.gz",
              "environment/deps.tar.gz", "tests/test.sh", "tests/test_outputs.py", "tests/grade.py",
              "solution/solve.sh", "solution/solution.patch", "solution/apply_patch.py", "evidence/validation.json",
              "evidence/validation.md", "fail_to_pass.json", "pass_to_pass.json"):
        assert f in files["package_files"], f
    assert "test_inside_range" not in files["instruction"]  # the solver does not see the tests
    import tomllib  # values Harbor 0.25 accepts (checked with `harbor` lint/run on a generated package)
    toml = tomllib.loads(next(Path(p) for p in Path(cfg.CONFIG.data_dir).glob("factory/*/tasks/*/package/task.toml")).read_text())
    assert toml["environment"]["network_mode"] == "no-network" and toml["verifier"]["environment_mode"] == "separate"
    assert "environment/meta/calc_demo-0.1.0.dist-info/METADATA" in files["package_files"]  # same metadata as the sandbox
    z = u.get(f"{V1}/tasks/{t['id']}/package.zip")
    assert z.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert f"{t['slug']}/task.toml" in names
    ej = u.get(f"{V1}/tasks/{t['id']}/export.json")
    assert ej.status_code == 200 and ej.json()["validations"][0]["valid"] is True
    md = u.get(f"{V1}/tasks/{t['id']}/export.md").text
    assert "VALID" in md and "Wrong-solution probes" in md and "```diff" in md
    assert u.get(f"{V1}/workspaces/{u.ws}/exports/tasks.json").json()["count"] == 1
    assert "Add clamp() to calc" in u.get(f"{V1}/workspaces/{u.ws}/exports/tasks.md").text
    assert u.get(f"{V1}/workspaces/{u.ws}/exports/packages.zip").status_code == 200
    other = account()
    assert other.get(f"{V1}/tasks/{t['id']}/package.zip").status_code == 404

    # the package runs on its own: build the environment, verify without and with the reference solution
    pkg = cfg.CONFIG.data_dir / u.get(f"{V1}/tasks/{t['id']}").json()["package_path"]
    rewards = _run_package(pkg)
    assert rewards == {"nop": "0", "oracle": "1"}, rewards

    # repeatable: validate again from the stored sources
    job = _run(u, f"{V1}/tasks/{t['id']}/validate")
    assert job["status"] == "succeeded" and job["result"]["valid"] is True, job
    with session_scope() as db:
        runs = db.scalars(select(ValidationRun).join(ValidationResult, ValidationResult.run_id == ValidationRun.id)
                          .where(ValidationResult.task_id == t["id"])).all()
        # rejected first attempt, valid second attempt, valid re-validation
        assert [r.all_valid for r in sorted(runs, key=lambda r: r.id)] == [False, True, True]
        assert all(Path(cfg.CONFIG.data_dir / r.evidence_path).is_file() for r in runs)
    ov = u.get(f"{V1}/workspaces/{u.ws}/overview").json()
    assert ov["tasks"]["valid"] == 1 and ov["validation_runs"] == 3


def _run_package(pkg: Path) -> dict:
    """Harbor-style check of a package with plain Docker: NOP (no solution) and Oracle (solve.sh)."""
    tag = f"devfactory-test-{pkg.parent.name}"[:60].lower()
    subprocess.run(["docker", "build", "-q", "-t", tag, str(pkg / "environment")], check=True, capture_output=True, timeout=600)
    out = {}
    try:
        for mode in ("nop", "oracle"):
            cmd = ("bash /solution/solve.sh && " if mode == "oracle" else "") + "bash /tests/test.sh; cat /logs/verifier/reward.txt"
            r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{pkg / 'tests'}:/tests:ro",
                                "-v", f"{pkg / 'solution'}:/solution:ro", tag, "bash", "-c", cmd],
                               capture_output=True, text=True, timeout=600)
            out[mode] = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-500:]
    finally:
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)
    return out


def test_spec_probe_and_duplicate_rules(tmp_path):
    """Unit checks of the server-side rules (no Docker, no model)."""
    sc, problems = factory_gen.check_spec(SPEC, GOOD_TESTS)
    assert problems == [] and sc["unmapped_tests"] == []
    _, problems = factory_gen.check_spec({**SPEC, "acceptance_criteria": [
        {"id": "AC1", "text": "x", "tests": ["test_missing"]}, {"id": "AC2", "text": "y", "tests": []}]}, GOOD_TESTS)
    assert any("not in the feature-test file" in p for p in problems) and any("not mapped" in p for p in problems)
    assert factory_gen.test_names("class TestA:\n    def test_x(self):\n        pass\n\ndef test_y():\n    pass\n") == \
        ["TestA::test_x", "test_y"]
    assert factory_gen.is_test_path("tests/test_a.py") and factory_gen.is_test_path("pkg/conftest.py")
    assert not factory_gen.is_test_path("calc.py")

    tree = tmp_path / "base"
    tree.mkdir()
    (tree / "calc.py").write_text(BASE_CALC)
    ref = {"calc.py": {"data": REF_CALC.encode(), "status": "M"}}
    ps = factory_gen.probes(tree, ref)
    assert len(ps) == 2 and all(p["id"].startswith("revert-region:calc.py") for p in ps)
    doc_only = {"calc.py": {"data": BASE_CALC.replace('return a + b', '"""Sum."""\n    return a + b').encode(), "status": "M"}}
    assert factory_gen.probes(tree, doc_only) == []  # a docstring-only region is not a behaviour change

    patch = factory_package.unified_patch(tree, {**ref, "new.py": {"data": b"X = 1", "status": "A"}})
    factory_package.check_patch(tree, {**ref, "new.py": {"data": b"X = 1", "status": "A"}}, patch)
    assert "\\ No newline at end of file" in patch

    with session_scope() as db:
        assert db.scalar(select(CodingTask.id).limit(0)) is None
