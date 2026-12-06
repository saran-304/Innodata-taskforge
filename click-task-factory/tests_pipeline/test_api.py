"""Dashboard/backend integration tests against the real output/ directory."""

from __future__ import annotations

import json

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from app.main import SETTINGS, app  # noqa: E402

client = TestClient(app)
OUTPUT = SETTINGS.output_dir


def test_health_and_index():
    health = client.get("/api/health").json()
    assert health["status"] == "healthy" and health["product"] == "DEVFACTORY" and "git_available" in health
    page = client.get("/")
    assert page.status_code == 200 and "DEVFACTORY" in page.text
    csp = page.headers["content-security-policy"]
    assert "unsafe-inline" not in csp and "script-src 'self';" in csp
    assert client.get("/app").status_code == 200
    legacy = client.get("/factory")
    assert legacy.status_code == 200 and "unsafe-inline" in legacy.headers["content-security-policy"]


@pytest.mark.skipif(not (OUTPUT / "repository_analysis.json").exists(), reason="pipeline not run")
def test_overview_matches_output_files():
    o = client.get("/api/overview").json()
    analysis = json.loads((OUTPUT / "repository_analysis.json").read_text())
    assert o["baseline"]["commit"] == analysis["baseline"]["commit"]
    disc = json.loads((OUTPUT / "feature_discovery.json").read_text())
    assert o["discovery"]["candidates"] == disc["candidate_count"]
    if (OUTPUT / "validation_report.json").exists():
        v = json.loads((OUTPUT / "validation_report.json").read_text())
        for task in o["tasks"]:
            if task["slug"] in v["tasks"]:
                assert task["oracle"] == v["tasks"][task["slug"]]["oracle"]["reward"]
                assert task["nop"] == v["tasks"][task["slug"]]["nop"]["reward"]


@pytest.mark.skipif(not (OUTPUT / "feature_discovery.json").exists(), reason="pipeline not run")
def test_task_detail_and_unknown_task():
    o = client.get("/api/overview").json()
    slug = o["tasks"][0]["slug"]
    detail = client.get(f"/api/tasks/{slug}").json()
    assert detail["slug"] == slug and detail["spec"]["slug"] == slug
    assert client.get("/api/tasks/not-a-task").status_code == 404


AUTH = {"Authorization": "Bearer test-token-123"}


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("TASKFORGE_API_TOKEN", "test-token-123")


def test_unknown_action_and_doc_are_404(token):
    assert client.post("/api/actions/format-disk", headers=AUTH).status_code == 404
    assert client.get("/api/docs/../../etc/passwd").status_code == 404


def test_history_contains_legacy_evidence():
    rows = client.get("/api/history").json()
    assert any(r["source"] == "legacy" and r["reward"] == 1.0 for r in rows)


def test_action_runs_real_stage_and_reports_log(token, monkeypatch, tmp_path):
    # Run the real analyze stage, but write its output to a temporary directory so the
    # recorded pipeline artefacts in output/ are never touched by the test suite.
    import dataclasses

    monkeypatch.setattr(main, "SETTINGS", dataclasses.replace(main.SETTINGS, output_dir=tmp_path))
    job = client.post("/api/actions/analyze", headers=AUTH).json()
    import time

    for _ in range(120):
        state = client.get(f"/api/actions/job/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.5)
    assert state["status"] == "succeeded", state
    assert any("analysis:" in line for line in state["log"])
    assert (tmp_path / "repository_analysis.json").exists()
