"""Regression comparison (baseline vs NOP vs Oracle) and validation-report merging."""

from __future__ import annotations

import json
from pathlib import Path

from taskforge import pipeline, regression
from taskforge.config import Settings


def _junit(path: Path, cases: dict[str, str]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    body = []
    for tid, status in cases.items():
        file, name = tid.split("::")
        cls = file.removesuffix(".py").replace("/", ".")
        inner = {"failed": "<failure message='x'/>", "skipped": "<skipped/>", "passed": ""}[status]
        body.append(f'<testcase classname="{cls}" name="{name}">{inner}</testcase>')
    (path / "regression_junit.xml").write_text(f"<testsuites><testsuite>{''.join(body)}</testsuite></testsuites>")


def _package(tmp: Path, p2p: list[str]) -> Path:
    pkg = tmp / "pkg"
    (pkg / "tests").mkdir(parents=True)
    (pkg / "tests" / "pass_to_pass.json").write_text(json.dumps({"tests": p2p}))
    return pkg


def test_new_failures_are_separated_from_baseline_failures(tmp_path):
    base = {"tests/test_a.py::test_1": "passed", "tests/test_a.py::test_2": "passed", "tests/test_pager.py::test_p": "failed"}
    _junit(tmp_path / "base", base)
    _junit(tmp_path / "nop" / "verifier", base)
    _junit(tmp_path / "oracle" / "verifier", {**base, "tests/test_a.py::test_2": "failed"})
    entry = {"nop": {"trial_dir": str(tmp_path / "nop")}, "oracle": {"trial_dir": str(tmp_path / "oracle")}}
    cmp = regression.compare(tmp_path / "base", entry, _package(tmp_path, ["tests/test_a.py::test_1", "tests/test_a.py::test_2"]))
    assert cmp["baseline_failures"] == ["tests/test_pager.py::test_p"]
    assert cmp["modes"]["nop"]["newly_failing_count"] == 0
    assert cmp["modes"]["oracle"]["newly_failing_vs_baseline"] == ["tests/test_a.py::test_2"]
    assert cmp["modes"]["oracle"]["pass_to_pass_passed"] == 1
    assert cmp["no_new_failures"] is False


def test_missing_evidence_is_reported_as_unknown(tmp_path):
    cmp = regression.compare(tmp_path / "nothing", {"nop": {}, "oracle": {}}, _package(tmp_path, []))
    assert cmp["no_new_failures"] is None
    assert all(not m["available"] for m in cmp["modes"].values())


def test_partial_validation_keeps_other_tasks(tmp_path, monkeypatch):
    s = Settings()
    s.output_dir = tmp_path / "out"
    s.validation_dir = tmp_path / "runs"
    s.output_dir.mkdir()
    (s.output_dir / "task_diversity_report.json").write_text(json.dumps({"selected": ["click-retry-decorator", "click-option-grouping"]}))
    prev = {"run_id": "old", "tasks": {"click-option-grouping": {"valid": True, "lint": {"passed": True},
            "nop": {"reward": 0.0, "outcome": "completed"}, "oracle": {"reward": 1.0, "outcome": "completed"}}}}
    (s.output_dir / "validation_report.json").write_text(json.dumps(prev))
    (s.output_dir / "feature_discovery.json").write_text(json.dumps({"candidates": []}))
    monkeypatch.setattr(pipeline.harbor, "harbor_version", lambda settings: "0.25.0")
    monkeypatch.setattr(pipeline.harbor, "lint", lambda *a, **k: {"passed": True, "findings": []})
    run = lambda pkg, agent, out, settings: {"reward": 0.0 if agent == "nop" else 1.0, "outcome": "completed",
                                             "matches_expectation": True, "trial_dir": None}
    monkeypatch.setattr(pipeline.harbor, "run", run)
    monkeypatch.setattr(pipeline.quality, "evaluate", lambda *a, **k: {"accepted": True})
    report = pipeline.stage_validate(s, lambda m: None, only=["click-retry-decorator"], run_id="new")
    assert set(report["tasks"]) == {"click-retry-decorator", "click-option-grouping"}
    assert report["tasks"]["click-option-grouping"]["run_id"] == "old"
    assert report["tasks"]["click-retry-decorator"]["run_id"] == "new"
    assert report["all_valid"] is True and report["runs"] == ["new", "old"]
    summary = json.loads((s.validation_dir / "new" / "validation_summary.json").read_text())
    assert list(summary["tasks"]) == ["click-retry-decorator"]
