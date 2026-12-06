"""Local-only demo mode: off by default, refused for non-local or proxied requests, and it changes no
other route's checks."""

from __future__ import annotations

import pytest

V1 = "/api/v1"
H = {"x-devfactory-demo": "1"}


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app
    from app.saas import ratelimit

    ratelimit.reset()
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setenv("DEVFACTORY_DEMO_MODE", "1")
    monkeypatch.delenv("DEVFACTORY_DEMO_HOSTS", raising=False)
    monkeypatch.delenv("DEVFACTORY_DEMO_ALLOW_PRODUCTION", raising=False)


def test_off_by_default(client, monkeypatch):
    monkeypatch.delenv("DEVFACTORY_DEMO_MODE", raising=False)
    assert client.get(f"{V1}/auth/config").json()["demo_mode"] is False
    r = client.post(f"{V1}/auth/demo", headers=H)
    assert r.status_code == 403 and "off" in r.json()["detail"]


def test_local_demo_sign_in(client, demo_on):
    local = {**H, "host": "localhost:8000"}
    assert client.get(f"{V1}/auth/config", headers={"host": "127.0.0.1:8000"}).json()["demo_mode"] is True
    assert client.post(f"{V1}/auth/demo", headers={"host": "localhost"}).status_code == 400  # header required
    r = client.post(f"{V1}/auth/demo", headers=local)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["email"] == "demo@devfactory.local" and len(me["workspaces"]) == 1
    # the session is an ordinary one: CSRF still applies to writes
    ws = me["workspaces"][0]["id"]
    assert client.get(f"{V1}/workspaces/{ws}/overview", headers={"host": "localhost"}).status_code == 200
    no_csrf = client.post(f"{V1}/workspaces/{ws}/factory/sessions", json={"repository_id": 1},
                          headers={"host": "localhost", "x-csrf-token": "wrong"})
    assert no_csrf.status_code == 403
    # signing in again reuses the same account and workspace
    again = client.post(f"{V1}/auth/demo", headers=local).json()
    assert again["id"] == me["id"] and again["workspaces"] == me["workspaces"]
    # the demo account cannot sign in with a password
    assert client.post(f"{V1}/auth/login", json={"email": "demo@devfactory.local", "password": "x" * 12}).status_code == 401


@pytest.mark.parametrize("headers, why", [
    ({"host": "devfactory.example.com"}, "localhost"),
    ({"host": "localhost", "x-forwarded-for": "203.0.113.9"}, "reverse proxy"),
    ({"host": "localhost", "forwarded": "for=203.0.113.9"}, "reverse proxy"),
    ({"host": "localhost", "origin": "https://evil.example"}, "cross-site"),
])
def test_refused_when_not_local(client, demo_on, headers, why):
    r = client.post(f"{V1}/auth/demo", headers={**H, **headers})
    assert r.status_code == 403 and why in r.json()["detail"]
    assert client.get(f"{V1}/auth/config", headers=headers).json()["demo_mode"] is False


def test_production_needs_explicit_switch(client, demo_on, monkeypatch):
    monkeypatch.setenv("TASKFORGE_ENV", "production")
    r = client.post(f"{V1}/auth/demo", headers={**H, "host": "localhost"})
    assert r.status_code == 403 and "production" in r.json()["detail"]
    monkeypatch.setenv("DEVFACTORY_DEMO_ALLOW_PRODUCTION", "1")
    assert client.post(f"{V1}/auth/demo", headers={**H, "host": "localhost"}).status_code == 200


def test_public_client_address_refused(demo_on):
    from fastapi.testclient import TestClient

    from app.main import app

    c = TestClient(app, client=("203.0.113.7", 40000))
    r = c.post(f"{V1}/auth/demo", headers={**H, "host": "localhost"})
    assert r.status_code == 403 and "local connections" in r.json()["detail"]


def test_extra_trusted_host(client, demo_on, monkeypatch):
    monkeypatch.setenv("DEVFACTORY_DEMO_HOSTS", "judge-box.lan")
    assert client.post(f"{V1}/auth/demo", headers={**H, "host": "judge-box.lan:8000"}).status_code == 200
