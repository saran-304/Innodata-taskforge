"""Gemini provider: the real google-genai SDK, with the HTTP client it creates and owns itself, against a
simulated Gemini endpoint on 127.0.0.1 (tests_pipeline/fake_gemini.py)."""

from __future__ import annotations

import logging
import socket

import pytest

from app.saas import gemini
from tests_pipeline.fake_gemini import BAD_KEY, DROP, QUOTA_DAILY, FakeGemini, Hang, error, text

V1 = "/api/v1"
KEY = "AIzaSyTEST-not-a-real-key-0123456789abcdef"


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_ALLOWED_MODELS", raising=False)
    return FakeGemini().install(monkeypatch)


def test_check_success_sends_key_in_header_and_uses_configured_model(fake):
    fake.push(text("ok"))
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["ok"] is True and r["model"] == "gemini-2.5-flash"
    req = fake.requests[0]
    assert req["url"].endswith("/models/gemini-2.5-flash:generateContent")
    assert req["headers"]["x-goog-api-key"] == KEY and KEY not in req["url"]


@pytest.mark.parametrize("response,kind", [
    (QUOTA_DAILY, "quota_exhausted"),
    (error(429, "RESOURCE_EXHAUSTED", "Too many requests", [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
      "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}]), "rate_limited"),
    (BAD_KEY, "invalid_credentials"),
    (error(403, "PERMISSION_DENIED", "Permission denied"), "invalid_credentials"),
    (error(404, "NOT_FOUND", "models/x is not found"), "model_not_found"),
])
def test_errors_are_classified_and_429_is_not_retried(fake, response, kind):
    fake.push(response, text("should not be used"))
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["ok"] is False and r["error_kind"] == kind
    assert len(fake.requests) == 1  # no retry for 4xx: quota is not burned
    if kind == "quota_exhausted":
        assert r["retry_after_s"] == 17.0


def test_server_errors_are_retried_then_reported(fake):
    fake.push(error(503, "UNAVAILABLE", "overloaded"), error(503, "UNAVAILABLE", "overloaded"), error(503, "UNAVAILABLE", "overloaded"))
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["error_kind"] == "server_error" and len(fake.requests) == 3


def test_timeout_is_retried_then_reported(fake):
    fake.push(Hang(3), Hang(3), Hang(3))  # never answers within the client's timeout; the SDK retries timeouts
    r = gemini.check(KEY, "gemini-2.5-flash", timeout_s=0.5)
    assert r["ok"] is False and r["error_kind"] == "timeout"
    assert len(fake.requests) == 3 and gemini.open_sessions() == 0


def test_dropped_connection_is_a_connection_error(fake):
    fake.push(DROP)  # the server closes the connection without an answer (not retried by the SDK)
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["ok"] is False and r["error_kind"] == "connection_error" and "RemoteProtocolError" in r["error"]
    assert KEY not in r["error"] and len(fake.requests) == 1


def test_unreachable_endpoint_is_a_connection_error(fake, monkeypatch):
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{port}/")
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["ok"] is False and r["error_kind"] == "connection_error" and "ConnectError" in r["error"]
    assert KEY not in r["error"] and gemini.open_sessions() == 0


# ---------------------------------------------------------------- client lifecycle (regression: the SDK client
# was created as a temporary and garbage-collected before its request, closing its own connection pool:
# "RuntimeError: Cannot send a request, as the client has been closed")

@pytest.fixture
def closes(monkeypatch):
    """Counts closes of the SDK clients created during the test (``genai.Client.close``), without changing what
    close does. The spy keeps those clients referenced, so the SDK's own ``__del__`` (which closes again) does
    not run during the test: every counted close is one the application made. Clients of earlier tests that
    the garbage collector finalizes meanwhile are not counted."""
    from google import genai

    count = {"n": 0, "created": []}
    real_close, real_new = genai.Client.close, gemini._new_client

    def new(*args, **kwargs):
        client = real_new(*args, **kwargs)
        count["created"].append(client)
        return client

    def close(self):
        if any(self is c for c in count["created"]):
            count["n"] += 1
        return real_close(self)

    monkeypatch.setattr(gemini, "_new_client", new)
    monkeypatch.setattr(genai.Client, "close", close)
    return count


def test_connection_test_succeeds_with_the_sdk_owned_client(fake):
    fake.push(text("ok"))
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["ok"] is True, r  # before the fix: unexpected_error "Cannot send a request, as the client has been closed"
    assert r["reply_excerpt"] == "ok" and len(fake.requests) == 1


def test_consecutive_connection_tests_never_reuse_a_closed_client(fake, closes):
    for i in range(3):
        fake.push(text("ok"))
        r = gemini.check(KEY, "gemini-2.5-flash")
        assert r["ok"] is True and r.get("error_kind") is None, r
        assert closes["n"] == i + 1  # each test closed the client it opened, once
    assert len(fake.requests) == 3 and gemini.open_sessions() == 0


def test_session_keeps_one_open_client_for_all_its_calls(fake, closes):
    from google.genai import types

    config = types.GenerateContentConfig(max_output_tokens=16)
    fake.push(text("one"), text("two"), text("three"))
    with gemini.Session(KEY, timeout_s=10) as s:
        replies = [s.generate("gemini-2.5-flash", "hi", config).text for _ in range(3)]
        assert not s.closed and closes["n"] == 0 and gemini.open_sessions() >= 1
    assert replies == ["one", "two", "three"]
    assert len({r["client_port"] for r in fake.requests}) == 1  # one pooled keep-alive connection served all calls
    assert s.closed and closes["n"] == 1 and gemini.open_sessions() == 0


def test_closed_session_reports_honestly_and_sends_nothing(fake, closes):
    s = gemini.Session(KEY, timeout_s=10)
    s.close()
    s.close()  # idempotent
    assert closes["n"] == 1
    with pytest.raises(gemini.GeminiError) as info:
        s.generate("gemini-2.5-flash", "hi", None)
    assert info.value.kind == "client_closed" and "not sent" in str(info.value)
    assert fake.requests == []


def test_shutdown_closes_open_clients(fake, closes):
    from app.saas import app_setup

    a, b = gemini.Session(KEY), gemini.Session(KEY)
    done = gemini.Session(KEY)
    done.close()
    assert gemini.open_sessions() == 2
    app_setup._shutdown()  # the API lifespan's shutdown: stops the worker, then closes Gemini clients
    assert a.closed and b.closed and gemini.open_sessions() == 0 and closes["n"] == 3
    assert gemini.close_all() == 0


def test_request_interrupted_by_shutdown_is_reported_as_client_closed(fake):
    import threading
    import time

    fake.push(Hang(1.5))
    s, out = gemini.Session(KEY, timeout_s=10), {}

    def call():
        try:
            out["reply"] = s.generate("gemini-2.5-flash", "hi", None).text
        except gemini.GeminiError as exc:
            out["kind"] = exc.kind

    t = threading.Thread(target=call)
    t.start()
    deadline = time.monotonic() + 5
    while not fake.requests and time.monotonic() < deadline:
        time.sleep(0.02)
    assert gemini.close_all() == 1  # shutdown while the request is waiting for Gemini's answer
    t.join(10)
    assert out == {"kind": "client_closed"}  # never reported as a success or as an unexplained error


def test_job_closes_its_client_when_it_ends(fake, closes, monkeypatch):
    from app.saas import jobs
    from app.saas.db import session_scope

    seen = []

    def work(job, log):
        s = gemini.Session(KEY)
        assert jobs.on_job_end(s.close)
        seen.append(s)
        s.generate("gemini-2.5-flash", "first", None)
        s.generate("gemini-2.5-flash", "second", None)  # same client, still open
        if job.params.get("fail"):
            raise RuntimeError("handler failed after its calls")
        return {}

    monkeypatch.setitem(jobs.HANDLERS, "test.gemini", work)
    fake.push(text("a"), text("b"), text("c"), text("d"))
    with session_scope() as db:
        jobs.enqueue(db, "test.gemini", {}, workspace_id=None, user_id=None)
        jobs.enqueue(db, "test.gemini", {"fail": True}, workspace_id=None, user_id=None)
    jobs.drain()
    assert len(seen) == 2 and all(s.closed for s in seen) and closes["n"] == 2  # failed job closed its client too
    assert len(fake.requests) == 4 and gemini.open_sessions() == 0
    assert jobs.on_job_end(lambda: None) is False  # outside a job nothing is registered


def test_failures_are_logged_with_type_and_traceback_but_never_the_key(fake, caplog):
    caplog.set_level(logging.INFO, logger="devfactory.gemini")
    fake.push(DROP)
    assert gemini.check(KEY, "gemini-2.5-flash")["error_kind"] == "connection_error"
    failure = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(failure) == 1
    msg = failure[0].getMessage()
    assert "kind=connection_error" in msg and "exception=RemoteProtocolError" in msg and "Traceback" in msg
    caplog.clear()
    fake.push(BAD_KEY)  # Google's own answer: a warning with the classification, no traceback
    assert gemini.check(KEY, "gemini-2.5-flash")["error_kind"] == "invalid_credentials"
    assert [r.levelno for r in caplog.records] == [logging.WARNING] and "Traceback" not in caplog.text
    assert KEY not in caplog.text


def test_model_allowlist_no_silent_fallback(fake, monkeypatch):
    r = gemini.check(KEY, "gemini-2.5-pro-paid-example")
    assert r["error_kind"] == "model_not_allowed" and fake.requests == []
    monkeypatch.setenv("GEMINI_ALLOWED_MODELS", "gemini-2.5-flash-lite")
    with pytest.raises(gemini.GeminiError):
        gemini.check_model("gemini-2.5-flash")
    assert gemini.check(None, "gemini-2.5-flash-lite")["error_kind"] == "missing_credentials"


def test_key_redaction_in_error_messages():
    assert KEY not in gemini.redact(f"boom {KEY} and AIzaSyOTHER_key_abcdefghijklmnopqrstuvwxyz012", KEY)
    assert "AIzaSyOTHER" not in gemini.redact("x AIzaSyOTHER_key_abcdefghijklmnopqrstuvwxyz012", None)


def test_workspace_gemini_key_save_test_and_never_returned(account, fake):
    u = account()
    base = f"{V1}/workspaces/{u.ws}/ai/providers"
    assert "gemini" in u.get(base).json()["supported"]
    assert u.put(f"{base}/gemini", json={"api_key": KEY, "model": "gemini-9-ultra"}).status_code == 422
    saved = u.put(f"{base}/gemini", json={"api_key": KEY, "model": "gemini-2.5-flash-lite"})
    assert saved.status_code == 200 and KEY not in saved.text and saved.json()["connected"] is False
    fake.push(QUOTA_DAILY)
    t = u.post(f"{base}/gemini/test").json()
    assert t["connected"] is False and t["last_error"].startswith("quota_exhausted") and KEY not in str(t)
    fake.push(text("ok"))
    t = u.post(f"{base}/gemini/test").json()
    assert t["connected"] is True and t["last_error"] == "" and t["model"] == "gemini-2.5-flash-lite"
    listing = u.get(base)
    assert KEY not in listing.text and listing.json()["mode"] == "ai"
    assert fake.requests[-1]["url"].endswith("/models/gemini-2.5-flash-lite:generateContent")


def test_connection_test_route_can_be_repeated_with_the_server_key(account, fake, monkeypatch):
    """The reported scenario: server GEMINI_API_KEY, gemini-2.5-flash, Settings → AI providers → Test, repeatedly."""
    u = account()
    base = f"{V1}/workspaces/{u.ws}/ai/providers"
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    for _ in range(3):
        fake.push(text("ok"))
        resp = u.post(f"{base}/gemini/test")
        t = resp.json()
        assert resp.status_code == 200 and t["connected"] is True and t["last_error"] == "", t
        assert t["model"] == "gemini-2.5-flash"
    listing = u.get(base).json()
    stored = [p for p in listing["workspace"] if p["provider"] == "gemini"][0]
    assert stored["connected"] is True and stored["last_error"] == ""
    assert len(fake.requests) == 3 and gemini.open_sessions() == 0
    fake.push(error(503, "UNAVAILABLE", "overloaded"), error(503, "UNAVAILABLE", "overloaded"),
              error(503, "UNAVAILABLE", "overloaded"))
    t = u.post(f"{base}/gemini/test").json()  # a failure is stored as a failure, with its reason
    assert t["connected"] is False and t["last_error"].startswith("server_error")


def test_server_key_used_when_no_workspace_key(account, fake, monkeypatch):
    u = account()
    base = f"{V1}/workspaces/{u.ws}/ai/providers"
    assert u.post(f"{base}/gemini/test").status_code == 404  # no key anywhere
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    assert u.get(base).json()["gemini_server"]["key_present"] is True
    fake.push(text("ok"))
    t = u.post(f"{base}/gemini/test").json()
    assert t["connected"] is True and t["key_hint"] == "server env"
    assert fake.requests[-1]["headers"]["x-goog-api-key"] == KEY
