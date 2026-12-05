"""Authentication, input validation, persistence and export behaviour of the backend."""

from __future__ import annotations

import json
import zipfile

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402
from taskforge import export, llm  # noqa: E402

client = TestClient(main.app)
AUTH = {"Authorization": "Bearer s3cret-token"}


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("TASKFORGE_API_TOKEN", "s3cret-token")


def test_write_endpoints_reject_non_loopback_without_token(monkeypatch):
    monkeypatch.delenv("TASKFORGE_API_TOKEN", raising=False)
    # TestClient's peer address is "testclient", i.e. not loopback.
    r = client.post("/api/actions/analyze")
    assert r.status_code == 403 and "localhost" in r.json()["detail"]
    assert client.post("/api/ai/providers/groq/test").status_code == 403


def test_write_endpoints_require_valid_token(token):
    assert client.post("/api/actions/analyze").status_code == 401
    assert client.post("/api/actions/analyze", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/auth/check", headers=AUTH).json() == {"authorized": True}


def test_protected_reads(monkeypatch, token):
    monkeypatch.setenv("TASKFORGE_PROTECT_READS", "1")
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/overview", headers=AUTH).status_code == 200
    assert client.get("/api/health").status_code == 200  # health stays public


def test_auth_status_never_reveals_token(token):
    body = client.get("/api/auth/status").text
    assert "s3cret-token" not in body and json.loads(body)["write_mode"] == "token"


def test_security_headers():
    r = client.get("/api/health")
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_input_validation(token):
    assert client.post("/api/actions/build", headers=AUTH, json={"only": ["../../etc"]}).status_code == 422
    assert client.post("/api/actions/validate", headers=AUTH, json={"run_id": "x; rm -rf /"}).status_code == 422
    assert client.post("/api/actions/discover", headers=AUTH, json={"mode": "magic"}).status_code == 422
    assert client.get("/api/tasks/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/actions/job/not-a-job").status_code == 404


def test_package_file_traversal_is_blocked():
    slug = client.get("/api/tasks").json()[0]["slug"]
    assert client.get(f"/api/tasks/{slug}/files/..%2F..%2Ftask_sources%2F{slug}%2Fspec.json").status_code == 404
    assert client.get(f"/api/tasks/{slug}/files/%2Fetc%2Fpasswd").status_code == 404


def test_rejected_package_cannot_be_downloaded():
    tasks = client.get("/api/tasks").json()
    rejected = [t for t in tasks if t["quality_accepted"] is False]
    accepted = [t for t in tasks if t["quality_accepted"]]
    if rejected:
        assert client.get(f"/api/tasks/{rejected[0]['slug']}/download").status_code == 409
    if accepted:
        r = client.get(f"/api/tasks/{accepted[0]['slug']}/download")
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        names = zipfile.ZipFile(__import__("io").BytesIO(r.content)).namelist()
        assert f"{accepted[0]['slug']}/task.toml" in names


def test_provider_status_and_missing_key(monkeypatch, token):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TASKFORGE_LLM_PROVIDER", raising=False)
    monkeypatch.setattr(main, "PROVIDER_TESTS", main.JOBS_FILE.parent / "provider_tests.jsonl")
    status = client.get("/api/ai/providers").json()
    assert status["active"] is None and not status["live_discovery_available"]
    r = client.post("/api/ai/providers/groq/test", headers=AUTH).json()
    assert r["ok"] is False and r["error_kind"] == "missing_credentials"


def test_provider_key_is_never_returned(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_" + "A" * 40)
    monkeypatch.delenv("TASKFORGE_LLM_PROVIDER", raising=False)
    body = client.get("/api/ai/providers").text
    assert "AAAAAAAAAA" not in body and json.loads(body)["active"] == "groq"
    assert llm._redact("key gsk_" + "A" * 40 + " leaked") == "key [redacted] leaked"


def test_invalid_key_is_reported_not_hidden(monkeypatch):
    import urllib.error

    monkeypatch.setenv("GROQ_API_KEY", "bad-key")

    def fake_post(url, headers, payload, timeout=120):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, __import__("io").BytesIO(b'{"error":"invalid api key bad-key"}'))

    monkeypatch.setattr(llm, "_post", fake_post)
    r = llm.check_provider("groq")
    assert r["ok"] is False and r["error_kind"] == "invalid_credentials" and r["http_status"] == 401
    assert "bad-key" not in r["error"]


def test_live_discovery_mode_fails_without_key(monkeypatch):
    from taskforge import discovery

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(llm.LLMNotConfigured):
        discovery.live_llm_candidates({}, mode="live")
    items, meta = discovery.live_llm_candidates({}, mode="stored")
    assert items == [] and meta["status"] == "skipped"


def test_jobs_persist_and_interrupted_on_restart(token, monkeypatch):
    main.JOBS.clear()
    main.JOBS["abcdef0123"] = {"id": "abcdef0123", "action": "build", "params": {}, "status": "running",
                               "started_at": "2026-01-01T00:00:00+00:00", "log": ["x"]}
    main._save_jobs()
    main.JOBS.clear()
    main._load_jobs()
    job = main.JOBS["abcdef0123"]
    assert job["status"] == "interrupted" and "server stopped" in job["error"]
    # an interrupted job can be retried; a running one would conflict
    monkeypatch.setattr(main, "_execute", lambda action, params, log: {"ok": True})
    monkeypatch.setattr(main, "_docker_status", lambda: {"available": True})
    r = client.post("/api/actions/job/abcdef0123/retry", headers=AUTH)
    assert r.status_code == 200 and r.json()["retry_of"] == "abcdef0123"
    main.JOBS.clear()


def test_review_requires_existing_candidate(token, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "REVIEWS_FILE", tmp_path / "reviews.json")
    r = client.post("/api/discovery/reviews", headers=AUTH, json={"title": "No such feature", "decision": "approved"})
    assert r.status_code in (404,)
    title = client.get("/api/discovery").json()["candidates"][0]["title"]
    r = client.post("/api/discovery/reviews", headers=AUTH, json={"title": title, "decision": "needs_changes", "note": "x"})
    assert r.status_code == 200 and r.json()["decision"] == "needs_changes"
    assert client.post("/api/discovery/reviews", headers=AUTH, json={"title": title, "decision": "maybe"}).status_code == 422


def test_secret_scan_flags_keys_and_forbidden_files(tmp_path):
    (tmp_path / "ok.py").write_text("x = 1\n")
    assert export.scan_for_secrets(tmp_path) == []
    (tmp_path / "leak.py").write_text('KEY = "gsk_' + "b" * 30 + '"\n')
    (tmp_path / ".env").write_text("A=1\n")
    hits = export.scan_for_secrets(tmp_path)
    assert any("leak.py" in h for h in hits) and any(".env" in h for h in hits)


def test_manifest_trace():
    index = [{"task": "click-retry-decorator", "folder": "generated_tasks/task_01/click-retry-decorator", "validation_run": "r1"}]
    assert export._trace("generated_tasks/task_01/click-retry-decorator/task.toml", index) == {"task": "click-retry-decorator", "validation_run": "r1"}
    assert export._trace("validation/taskforge_runs/r1/click-retry-decorator/nop/x", index)["validation_run"] == "r1"
    assert export._trace("documentation/README.md", index) == {}


def test_container_stages_refused_without_docker(token, monkeypatch):
    monkeypatch.setattr(main, "_docker_status", lambda: {"available": False, "error": "docker not found"})
    r = client.post("/api/actions/build", headers=AUTH)
    assert r.status_code == 503 and "Docker" in r.json()["detail"]
    monkeypatch.setattr(main, "_docker_status", lambda: {"available": True})
    monkeypatch.setattr(main, "_harbor_version", lambda: None)
    assert client.post("/api/actions/validate", headers=AUTH).status_code == 503


def test_production_job_log_hides_traceback(monkeypatch):
    """A failing job keeps its error, but server paths stay out of the job log in production."""

    def boom(action, params, log):
        raise RuntimeError("stage exploded")

    monkeypatch.setattr(main, "_execute", boom)
    for env, expect_tb in (("production", False), ("development", True)):
        monkeypatch.setattr(main, "ENVIRONMENT", env)
        job_id = f"tbtest{env[:4]}"
        main.JOBS[job_id] = {"id": job_id, "action": "analyze", "params": {}, "status": "running",
                                "started_at": main._now(), "log": []}
        main._run_job(job_id)
        job = main.JOBS.pop(job_id)
        assert job["status"] == "failed" and job["error"] == "RuntimeError: stage exploded"
        text = "\n".join(job["log"])
        assert ("Traceback" in text) is expect_tb
        if not expect_tb:
            assert "server log" in text and ".py" not in text


def test_export_fails_loudly_on_missing_required_item(tmp_path):
    with pytest.raises(FileNotFoundError, match="required item missing"):
        export._copy_required(tmp_path / "Dockerfile", tmp_path / "out" / "Dockerfile")
    # every required source and deployment item exists in the repository
    root = export.Path(main.SETTINGS.factory_root)
    missing = [i for i in export.SOURCE_ITEMS if not (root / i).exists()]
    missing += [i for i in export.DEPLOYMENT_ITEMS if not (root.parent / i).exists()]
    assert missing == []
