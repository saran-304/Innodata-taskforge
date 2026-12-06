"""Sandbox status for API routes when the jobs run in a separate worker (Docker Compose): the worker reports
what its Docker sees through the shared data directory; a missing or stale report means "unavailable"."""

from __future__ import annotations

import json
import time

import pytest

from app.saas import config as cfg
from app.saas import jobs, sandbox


def test_local_docker_is_used_when_this_process_has_it(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg.CONFIG, "run_worker_in_process", False)  # e.g. tests draining jobs, one-machine setups
    monkeypatch.setattr(cfg.CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(sandbox, "available", lambda: (True, "Docker 99"))
    assert sandbox.status() == (True, "Docker 99")


def test_in_process_worker_checks_docker_directly(monkeypatch):
    monkeypatch.setattr(cfg.CONFIG, "run_worker_in_process", True)
    monkeypatch.setattr(sandbox, "available", lambda: (True, "Docker 99"))
    assert sandbox.status() == (True, "Docker 99")


def test_separate_worker_report_is_used_only_while_fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg.CONFIG, "run_worker_in_process", False)
    monkeypatch.setattr(cfg.CONFIG, "data_dir", tmp_path)
    no_docker = lambda: (False, "Docker is not installed on this worker")  # noqa: E731 - the API process (web container)
    monkeypatch.setattr(sandbox, "available", no_docker)
    ok, why = sandbox.status()
    assert not ok and "no job worker has reported" in why

    monkeypatch.setattr(sandbox, "available", lambda: (True, "Docker 99"))
    w = jobs.Worker(name="t", report_sandbox_s=30)
    w._stop.set()  # loop body is not run; report directly as the loop would
    sandbox.report_status(w.id)
    monkeypatch.setattr(sandbox, "available", no_docker)
    ok, why = sandbox.status()
    assert ok and why == "Docker 99 (reported by the job worker)"

    rep = json.loads((tmp_path / sandbox.STATUS_FILE).read_text())
    rep["at"] = time.time() - sandbox.STATUS_MAX_AGE_S - 5
    (tmp_path / sandbox.STATUS_FILE).write_text(json.dumps(rep))
    ok, why = sandbox.status()
    assert not ok and "has not reported" in why


def test_worker_loop_publishes_status(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg.CONFIG, "data_dir", tmp_path)
    monkeypatch.setattr(sandbox, "available", lambda: (False, "Docker is not installed on this worker"))
    w = jobs.Worker(name="t", poll_s=0.01, report_sandbox_s=30)
    monkeypatch.setattr(jobs, "claim", lambda *a, **k: w._stop.set())  # one iteration, then stop
    w.loop()
    rep = json.loads((tmp_path / sandbox.STATUS_FILE).read_text())
    assert rep["available"] is False and rep["worker"] == w.id


def test_requirements_prefer_test_groups_and_project_metadata_is_static_only(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "my-pkg"\nversion = "1.2.3"\ndependencies = ["attrs"]\n'
        '[dependency-groups]\ndev = ["ruff", "tox"]\ntests = ["pytest", "hypothesis"]\n')
    assert sandbox._requirements(tmp_path) == ["attrs", "pytest", "hypothesis"]
    meta = sandbox.project_metadata(tmp_path)
    assert meta["my_pkg-1.2.3.dist-info/METADATA"] == b"Metadata-Version: 2.1\nName: my-pkg\nVersion: 1.2.3\n"

    # "dev" only when there is no test group; dynamic version; hostile names write nothing
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\ndynamic = ["version"]\n'
                                             '[project.optional-dependencies]\ndev = ["pytest-mock"]\n')
    assert sandbox._requirements(tmp_path) == ["pytest-mock", "pytest"]
    assert list(sandbox.project_metadata(tmp_path)) == ["x-0+devfactory.dist-info/METADATA", "x-0+devfactory.dist-info/INSTALLER"]
    for bad in ('"../evil"', '"a\\nVersion: 9"', '"a/b"', "42"):
        (tmp_path / "pyproject.toml").write_text(f'[project]\nname = {bad}\nversion = "1"\n')
        assert sandbox.project_metadata(tmp_path) == {}


@pytest.mark.skipif(not sandbox.available()[0], reason="needs Docker")
def test_real_sandbox_gives_package_metadata_and_survives_a_collection_error(tmp_path):
    work, scratch = tmp_path / "work", tmp_path / "scratch"
    (work / "src" / "demo_pkg").mkdir(parents=True)
    (work / "tests").mkdir()
    scratch.mkdir()
    (work / "pyproject.toml").write_text('[project]\nname = "demo-pkg"\nversion = "0.4.2"\n')
    (work / "src" / "demo_pkg" / "__init__.py").write_text("VALUE = 7\n")
    (work / "tests" / "test_ok.py").write_text(
        "import importlib.metadata\nimport demo_pkg\n\n\ndef test_value():\n    assert demo_pkg.VALUE == 7\n\n\n"
        "def test_version():\n    assert importlib.metadata.version('demo-pkg') == '0.4.2'\n")
    (work / "tests" / "test_broken.py").write_text("import does_not_exist\n")
    r = sandbox.run_tests(work, scratch, None, lambda _m: None)
    if r["status"] == "error" and "pytest could not be installed" in (r.get("reason") or ""):
        pytest.skip("no package index and no vendored wheels")
    outcomes = {t["nodeid"]: t["outcome"] for t in r["tests"]}
    assert outcomes["tests/test_ok.py::test_value"] == "passed"
    assert outcomes["tests/test_ok.py::test_version"] == "passed"  # metadata from pyproject.toml, no build
    assert r["counts"].get("errors") == 1 and r["status"] == "failed"  # the broken module is reported, not hiding the rest
    assert r["project_metadata"] == ["demo_pkg-0.4.2.dist-info"]
