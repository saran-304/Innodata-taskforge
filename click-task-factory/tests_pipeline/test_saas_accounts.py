"""SaaS Phase 1: accounts, sessions, CSRF, workspaces, roles, audit, dashboard,
factory import and AI-provider credential storage.

Runs against the throw-away database configured in conftest.py.
"""

from __future__ import annotations

import pytest

pytest.importorskip("sqlalchemy")
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.main import app  # noqa: E402
from app.saas import ratelimit, security  # noqa: E402
from app.saas.db import session_scope  # noqa: E402
from app.saas.models import AIProviderConnection, AuthSession, PasswordResetToken, User  # noqa: E402

V1 = "/api/v1"


# --------------------------------------------------------------------------- auth


def test_auth_config_reports_unconfigured_features():
    c = TestClient(app).get(f"{V1}/auth/config").json()
    assert c == {"signup_enabled": True, "password_reset_email": False, "github_oauth_configured": False,
                 "demo_mode": False}


def test_signup_sets_httponly_session_and_readable_csrf_cookie(account):
    u = account(display_name="Ada", workspace_name="Ada Labs")
    assert u.me["email"] == u.email and u.me["display_name"] == "Ada"
    assert u.me["workspaces"][0]["role"] == "owner" and u.me["workspaces"][0]["name"] == "Ada Labs"
    raw = [h for h in u.get(f"{V1}/auth/me").request.headers.get("cookie", "").split("; ")]
    assert any(x.startswith("tf_session=") for x in raw)
    # cookie flags come from the signup response
    fresh = TestClient(app)
    ratelimit.reset()
    r = fresh.post(f"{V1}/auth/signup", json={"email": "flags-" + u.email, "password": "Correct-Horse-9"})
    cookies = r.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith("tf_session="))
    csrf = next(c for c in cookies if c.startswith("tf_csrf="))
    assert "HttpOnly" in session and "SameSite=lax" in session
    assert "HttpOnly" not in csrf
    # the session token is stored hashed, never in clear
    token = session.split(";")[0].split("=", 1)[1]
    with session_scope() as db:
        assert db.scalar(select(AuthSession).where(AuthSession.token_hash == token)) is None
        assert db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash(token))) is not None


def test_password_hash_is_scrypt_not_plaintext(account):
    u = account()
    with session_scope() as db:
        stored = db.scalar(select(User.password_hash).where(User.email == u.email))
    assert u.password not in stored and stored.startswith("scrypt$")
    assert security.verify_password(u.password, stored) and not security.verify_password("wrong", stored)


@pytest.mark.parametrize("password", ["short1A", "alllowercase123", "ALLUPPERCASE123", "NoDigitsHereAtAll"])
def test_weak_passwords_rejected(password):
    ratelimit.reset()
    r = TestClient(app).post(f"{V1}/auth/signup", json={"email": "weak@example.test", "password": password})
    assert r.status_code == 422 and "password needs" in r.json()["detail"]


def test_invalid_email_and_duplicate_signup(account):
    ratelimit.reset()
    c = TestClient(app)
    assert c.post(f"{V1}/auth/signup", json={"email": "not-an-email", "password": "Correct-Horse-9"}).status_code == 422
    u = account()
    ratelimit.reset()
    r = c.post(f"{V1}/auth/signup", json={"email": u.email.upper(), "password": "Correct-Horse-9"})
    assert r.status_code == 409


def test_login_logout_and_generic_error(account):
    u = account()
    ratelimit.reset()
    c = TestClient(app)
    bad_pw = c.post(f"{V1}/auth/login", json={"email": u.email, "password": "Wrong-Password-1"})
    no_user = c.post(f"{V1}/auth/login", json={"email": "nobody-" + u.email, "password": "Wrong-Password-1"})
    assert bad_pw.status_code == no_user.status_code == 401
    assert bad_pw.json() == no_user.json()  # no account enumeration
    ok = c.post(f"{V1}/auth/login", json={"email": u.email, "password": u.password})
    assert ok.status_code == 200 and ok.json()["email"] == u.email
    c.headers["x-csrf-token"] = c.cookies.get("tf_csrf")
    assert c.get(f"{V1}/auth/me").status_code == 200
    assert c.post(f"{V1}/auth/logout").json() == {"signed_out": True}
    assert c.get(f"{V1}/auth/me").status_code == 401


def test_unauthenticated_requests_are_401():
    c = TestClient(app)
    for path in ("/auth/me", "/workspaces", "/workspaces/1/dashboard", "/github/status"):
        assert c.get(V1 + path).status_code == 401, path


def test_csrf_required_for_session_writes(account):
    u = account()
    good = u.headers.pop("x-csrf-token")
    assert u.patch(f"{V1}/auth/me", json={"display_name": "X"}).status_code == 403
    assert u.patch(f"{V1}/auth/me", json={"display_name": "X"}, headers={"x-csrf-token": "forged-value"}).status_code == 403
    # a token from another session does not work even if the cookie is overwritten to match
    other = account()
    stolen = other.cookies.get("tf_csrf")
    u.cookies.set("tf_csrf", stolen)
    assert u.patch(f"{V1}/auth/me", json={"display_name": "X"}, headers={"x-csrf-token": stolen}).status_code == 403
    u.cookies.set("tf_csrf", good)
    assert u.patch(f"{V1}/auth/me", json={"display_name": "X"}, headers={"x-csrf-token": good}).status_code == 200


def test_login_rejects_non_json_bodies():
    """A cross-site HTML form cannot send application/json; text/plain is refused."""
    ratelimit.reset()
    r = TestClient(app).post(f"{V1}/auth/login", content='{"email":"a@b.cc","password":"x"}',
                             headers={"content-type": "text/plain"})
    assert r.status_code == 422


def test_login_rate_limited_per_ip():
    ratelimit.reset()
    c = TestClient(app)
    codes = [c.post(f"{V1}/auth/login", json={"email": f"x{i}@example.test", "password": "Wrong-Password-1"}).status_code
             for i in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    ratelimit.reset()


def test_sessions_list_and_revoke_others(account):
    u = account()
    ratelimit.reset()
    second = TestClient(app)
    second.post(f"{V1}/auth/login", json={"email": u.email, "password": u.password})
    sessions = u.get(f"{V1}/auth/sessions").json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    assert u.post(f"{V1}/auth/sessions/revoke-others").json() == {"revoked": 1}
    assert second.get(f"{V1}/auth/me").status_code == 401
    assert u.get(f"{V1}/auth/me").status_code == 200


def test_password_change(account):
    u = account()
    assert u.post(f"{V1}/auth/password/change", json={"current_password": "nope", "new_password": "New-Password-77"}).status_code == 403
    assert u.post(f"{V1}/auth/password/change", json={"current_password": u.password, "new_password": "weak"}).status_code == 422
    assert u.post(f"{V1}/auth/password/change", json={"current_password": u.password, "new_password": "New-Password-77"}).status_code == 200
    ratelimit.reset()
    c = TestClient(app)
    assert c.post(f"{V1}/auth/login", json={"email": u.email, "password": u.password}).status_code == 401
    assert c.post(f"{V1}/auth/login", json={"email": u.email, "password": "New-Password-77"}).status_code == 200


def test_forgot_password_without_smtp_is_503_not_fake_success():
    ratelimit.reset()
    r = TestClient(app).post(f"{V1}/auth/password/forgot", json={"email": "someone@example.test"})
    assert r.status_code == 503 and "reset-link" in r.json()["detail"]


def test_reset_token_flow_single_use_and_signs_out_everywhere(account):
    from app.saas.routes_auth import issue_reset_token

    u = account()
    with session_scope() as db:
        token = issue_reset_token(db, db.scalar(select(User).where(User.email == u.email)))
    with session_scope() as db:  # stored hashed
        assert db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token)) is None
    ratelimit.reset()
    c = TestClient(app)
    assert c.post(f"{V1}/auth/password/reset", json={"token": token, "new_password": "weak"}).status_code == 422
    assert c.post(f"{V1}/auth/password/reset", json={"token": token, "new_password": "Reset-Password-5"}).json() == {"reset": True}
    assert c.post(f"{V1}/auth/password/reset", json={"token": token, "new_password": "Reset-Password-6"}).status_code == 400
    assert c.post(f"{V1}/auth/password/reset", json={"token": "x" * 40, "new_password": "Reset-Password-6"}).status_code == 400
    assert u.get(f"{V1}/auth/me").status_code == 401  # old session revoked
    assert c.post(f"{V1}/auth/login", json={"email": u.email, "password": "Reset-Password-5"}).status_code == 200


# --------------------------------------------------------------------------- workspaces


def test_workspace_isolation_between_users(account):
    alice, bob = account(), account()
    for path in ("", "/dashboard", "/jobs", "/usage", "/repositories", "/tasks", "/validation-runs", "/ai/providers"):
        assert bob.get(f"{V1}/workspaces/{alice.ws}{path}").status_code == 404, path
    assert bob.post(f"{V1}/workspaces/{alice.ws}/members", json={"email": bob.email, "role": "owner"}).status_code == 404
    assert bob.get(f"{V1}/workspaces/999999").status_code == 404
    assert [w["id"] for w in bob.get(f"{V1}/workspaces").json()] == [bob.ws]


def test_member_roles_and_last_owner_guard(account):
    owner, admin, member = account(), account(), account()
    ws = owner.ws
    assert owner.post(f"{V1}/workspaces/{ws}/members", json={"email": admin.email, "role": "admin"}).status_code == 200
    assert owner.post(f"{V1}/workspaces/{ws}/members", json={"email": member.email, "role": "member"}).status_code == 200
    assert owner.post(f"{V1}/workspaces/{ws}/members", json={"email": member.email, "role": "member"}).status_code == 409
    assert owner.post(f"{V1}/workspaces/{ws}/members", json={"email": "ghost@example.test"}).status_code == 404
    # members read, but cannot administer
    assert member.get(f"{V1}/workspaces/{ws}").json()["my_role"] == "member"
    assert member.get(f"{V1}/workspaces/{ws}/audit").status_code == 403
    assert member.post(f"{V1}/workspaces/{ws}/members", json={"email": "x@example.test"}).status_code == 403
    # admins cannot create or demote owners
    owner_id, member_id = owner.me["id"], member.me["id"]
    assert admin.patch(f"{V1}/workspaces/{ws}/members/{member_id}", json={"role": "owner"}).status_code == 403
    assert admin.patch(f"{V1}/workspaces/{ws}/members/{owner_id}", json={"role": "member"}).status_code == 403
    assert admin.delete(f"{V1}/workspaces/{ws}/members/{owner_id}").status_code == 403
    assert admin.patch(f"{V1}/workspaces/{ws}/members/{member_id}", json={"role": "admin"}).status_code == 200
    # the last owner cannot leave or be demoted
    assert owner.patch(f"{V1}/workspaces/{ws}/members/{owner_id}", json={"role": "admin"}).status_code == 409
    assert owner.delete(f"{V1}/workspaces/{ws}/members/{owner_id}").status_code == 409
    # a member can leave on their own
    assert member.delete(f"{V1}/workspaces/{ws}/members/{member_id}").status_code == 200
    assert member.get(f"{V1}/workspaces/{ws}").status_code == 404
    actions = [a["action"] for a in owner.get(f"{V1}/workspaces/{ws}/audit").json()]
    assert actions.count("member.added") == 2 and "member.role_changed" in actions and "member.removed" in actions


def test_new_workspace_and_dashboard_counts_start_at_zero(account):
    u = account()
    ws = u.post(f"{V1}/workspaces", json={"name": "Second"}).json()
    assert ws["role"] == "owner" and ws["slug"].startswith("second")
    d = u.get(f"{V1}/workspaces/{ws['id']}/dashboard").json()
    assert set(d["metrics"].values()) == {0}
    assert d["benchmarks"]["available"] is False
    assert d["recent_activity"][0]["action"] == "workspace.created"


def test_usage_reports_billing_as_not_implemented(account):
    u = account()
    usage = u.get(f"{V1}/workspaces/{u.ws}/usage").json()
    assert usage["plan"] == "free" and "no payment processing" in usage["billing"]
    assert usage["limits"]["repositories"] >= 1


# --------------------------------------------------------------------------- factory import


def test_factory_import_registers_real_tasks_and_harbor_runs(account):
    from app.main import SETTINGS

    specs = sorted(p.parent.name for p in SETTINGS.task_sources.glob("*/spec.json"))
    summaries = sorted(SETTINGS.validation_dir.glob("*/validation_summary.json"))
    if not specs or not summaries:
        pytest.skip("factory outputs not present")
    u = account()
    first = u.post(f"{V1}/workspaces/{u.ws}/factory/import").json()
    again = u.post(f"{V1}/workspaces/{u.ws}/factory/import").json()  # idempotent
    assert first["tasks"] == again["tasks"] == len(specs)
    assert first["validation_runs"] == again["validation_runs"]
    tasks = u.get(f"{V1}/workspaces/{u.ws}/tasks").json()
    assert sorted(t["slug"] for t in tasks) == specs and len(tasks) == len(specs)
    import json

    for t in tasks:
        q = SETTINGS.output_dir / "quality" / f"{t['slug']}.json"
        if q.is_file():
            accepted = json.loads(q.read_text())["accepted"]
            assert t["quality_accepted"] == accepted
            if not accepted:
                assert t["status"] == "quality_rejected"
        assert t["repository"] == "pallets/click" and t["starting_commit"] == SETTINGS.baseline_commit
    # every 'validated' status is backed by a recorded valid Harbor result
    for t in tasks:
        detail = u.get(f"{V1}/tasks/{t['id']}").json()
        if t["status"] == "validated":
            assert any(v["valid"] for v in detail["validations"])
            for v in detail["validations"]:
                if v["valid"]:
                    assert v["oracle_reward"] == 1.0 and v["nop_reward"] == 0.0
    runs = u.get(f"{V1}/workspaces/{u.ws}/validation-runs").json()
    for run in runs:
        assert (SETTINGS.factory_root / run["evidence_path"] / "validation_summary.json").is_file()
    d = u.get(f"{V1}/workspaces/{u.ws}/dashboard").json()["metrics"]
    assert d["tasks"] == len(specs) and d["validation_runs"] == len(runs)
    assert d["validated_tasks"] == sum(t["status"] == "validated" for t in tasks)


def test_factory_import_requires_admin(account):
    owner, member = account(), account()
    owner.post(f"{V1}/workspaces/{owner.ws}/members", json={"email": member.email, "role": "member"})
    assert member.post(f"{V1}/workspaces/{owner.ws}/factory/import").status_code == 403


def test_legacy_write_gate_accepts_platform_admin_session_only(account, monkeypatch):
    monkeypatch.delenv("TASKFORGE_API_TOKEN", raising=False)
    from app import main

    plain, admin = account(), account()
    with session_scope() as db:
        db.scalar(select(User).where(User.email == admin.email)).is_platform_admin = True
    # TestClient's peer is 'testclient', which is not loopback: the legacy gate applies.
    assert plain.post("/api/actions/not-a-stage").status_code in (401, 403)
    r = admin.post("/api/actions/not-a-stage")
    assert r.status_code == 404  # passed the gate; unknown action
    no_csrf = admin.post("/api/actions/not-a-stage", headers={"x-csrf-token": ""})
    assert no_csrf.status_code in (401, 403)
    assert main.SETTINGS is not None


# --------------------------------------------------------------------------- AI providers


def test_ai_provider_key_encrypted_and_never_returned(account, monkeypatch):
    from taskforge import llm

    u = account()
    key = "gsk_" + "A1b2C3d4" * 6
    seen = {}

    def fake_check(provider, timeout=30, api_key=None, model=None):
        seen.update(provider=provider, api_key=api_key)
        return {"ok": False, "error": "HTTP 401 (invalid key)", "error_kind": "auth"}

    monkeypatch.setattr(llm, "check_provider", fake_check)
    listed = u.get(f"{V1}/workspaces/{u.ws}/ai/providers").json()
    assert listed["mode"].startswith("non-ai") and listed["supported"] == ["groq", "anthropic", "gemini"]
    saved = u.put(f"{V1}/workspaces/{u.ws}/ai/providers/groq", json={"api_key": key})
    assert saved.status_code == 200 and key not in saved.text
    assert saved.json()["key_hint"].endswith(key[-4:]) and saved.json()["connected"] is False
    tested = u.post(f"{V1}/workspaces/{u.ws}/ai/providers/groq/test")
    assert tested.status_code == 200 and key not in tested.text
    assert tested.json()["connected"] is False and seen == {"provider": "groq", "api_key": key}
    with session_scope() as db:
        row = db.scalar(select(AIProviderConnection).where(AIProviderConnection.workspace_id == u.ws))
        assert key not in row.key_encrypted and security.decrypt(row.key_encrypted) == key
    assert key not in u.get(f"{V1}/workspaces/{u.ws}/ai/providers").text
    audit = u.get(f"{V1}/workspaces/{u.ws}/audit").text
    assert key not in audit and "ai_provider.tested" in audit
    assert u.put(f"{V1}/workspaces/{u.ws}/ai/providers/openai", json={"api_key": key}).status_code == 404
    assert u.delete(f"{V1}/workspaces/{u.ws}/ai/providers/groq").json() == {"deleted": "groq"}


def test_ai_provider_connected_only_after_successful_test(account, monkeypatch):
    from taskforge import llm

    u = account()
    monkeypatch.setattr(llm, "check_provider", lambda *a, **k: {"ok": True, "latency_ms": 12})
    u.put(f"{V1}/workspaces/{u.ws}/ai/providers/anthropic", json={"api_key": "sk-ant-" + "x" * 30})
    assert u.get(f"{V1}/workspaces/{u.ws}/ai/providers").json()["mode"].startswith("non-ai")
    assert u.post(f"{V1}/workspaces/{u.ws}/ai/providers/anthropic/test").json()["connected"] is True
    assert u.get(f"{V1}/workspaces/{u.ws}/ai/providers").json()["mode"] == "ai"


def test_ai_provider_admin_only(account):
    owner, member = account(), account()
    owner.post(f"{V1}/workspaces/{owner.ws}/members", json={"email": member.email, "role": "member"})
    r = member.put(f"{V1}/workspaces/{owner.ws}/ai/providers/groq", json={"api_key": "k" * 20})
    assert r.status_code == 403


# --------------------------------------------------------------------------- encryption


def test_secret_encryption_round_trip_and_tamper_detection():
    blob = security.encrypt("top-secret-value")
    assert "top-secret-value" not in blob and security.decrypt(blob) == "top-secret-value"
    with pytest.raises(ValueError):
        security.decrypt(blob[:-4] + "AAAA")


def test_session_endpoint_answers_without_401(account):
    anon = TestClient(app).get("/api/v1/auth/session")
    assert anon.status_code == 200 and anon.json() == {"signed_in": False, "user": None}
    c = account()
    r = c.get("/api/v1/auth/session").json()
    assert r["signed_in"] is True and r["user"]["email"] == c.email
    c.post("/api/v1/auth/logout")
    assert c.get("/api/v1/auth/session").json()["signed_in"] is False
