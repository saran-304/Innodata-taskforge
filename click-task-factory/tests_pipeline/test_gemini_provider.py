"""Gemini provider: real google-genai SDK against a simulated Gemini endpoint."""

from __future__ import annotations

import httpx
import pytest

from app.saas import gemini
from tests_pipeline.fake_gemini import BAD_KEY, QUOTA_DAILY, FakeGemini, error, text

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


def test_timeout_and_connection_errors(fake):
    fake.push(*[httpx.ReadTimeout("slow")] * 3)  # the SDK retries transport errors, then gives up
    assert gemini.check(KEY, "gemini-2.5-flash")["error_kind"] == "timeout"
    assert len(fake.requests) == 3
    fake.push(*[httpx.ConnectError(f"refused for key {KEY}")] * 3)
    r = gemini.check(KEY, "gemini-2.5-flash")
    assert r["error_kind"] == "connection_error" and KEY not in r["error"]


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
