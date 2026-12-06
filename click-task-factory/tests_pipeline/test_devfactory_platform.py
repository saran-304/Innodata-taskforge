"""DEVFACTORY platform: GitHub App installations (simulated GitHub), development tasks,
approval gate for remote writes, and commit compare.

GitHub is replaced by httpx.MockTransport. The simulated GitHub verifies the app JWT's RS256
signature with the App's public key, so token issuance is exercised for real; GitHub's own
behaviour is not.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("cryptography")
import httpx  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.saas import config as cfg  # noqa: E402
from app.saas import github_app, jobs  # noqa: E402
from app.saas.db import session_scope  # noqa: E402
from app.saas.models import Approval, ConnectedRepository, GithubInstallation, utcnow  # noqa: E402
from app.saas.routes_approvals import ApprovalDenied, require_approval  # noqa: E402

V1 = "/api/v1"
INSTALL_ID = 4242


def _git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.test",
           "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.test"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def small_repo(tmp_path):
    root = tmp_path / "small"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def hello():\n    return 'hi'\n")
    (root / "README.md").write_text("# small\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "first")
    first = _git(root, "rev-parse", "HEAD")
    (root / "src" / "app.py").write_text("def hello():\n    return 'hello'\n\n\ndef bye():\n    return 'bye'\n")
    _git(root, "commit", "-qam", "second")
    return {"url": f"file://{root}", "first": first, "second": _git(root, "rev-parse", "HEAD")}


def _imported(u, small_repo):
    r = u.post(f"{V1}/workspaces/{u.ws}/repositories", json={"url": small_repo["url"]}).json()
    jobs.drain()
    return r["repository"]["id"]


# --------------------------------------------------------------------------- GitHub App


@pytest.fixture
def gh_app(monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    for k, v in {"github_app_id": "12345", "github_app_slug": "devfactory-test", "github_app_client_id": "Iv1.client",
                 "github_app_client_secret": "app-secret", "github_app_private_key": pem,
                 "github_app_webhook_secret": "hook-secret"}.items():
        monkeypatch.setattr(cfg.CONFIG, k, v)
    state = {"token_requests": 0, "installation_permissions": {"contents": "read", "metadata": "read"}, "uninstalled": False}

    def verify_jwt(request):
        token = request.headers["authorization"].split()[-1]
        head, payload, sig = token.split(".")
        pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
        key.public_key().verify(base64.urlsafe_b64decode(pad(sig)), f"{head}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
        claims = json.loads(base64.urlsafe_b64decode(pad(payload)))
        assert claims["iss"] == "12345" and claims["exp"] - claims["iat"] <= 600

    inst = lambda: {"id": INSTALL_ID, "account": {"login": "octo-org", "type": "Organization"},  # noqa: E731
                    "repository_selection": "selected", "permissions": state["installation_permissions"]}

    def handle(request: httpx.Request) -> httpx.Response:
        url, auth = request.url, request.headers.get("authorization", "")
        if str(url) == "https://github.com/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            ok = form.get("code") == ["good"] and form.get("client_secret") == ["app-secret"]
            return httpx.Response(200, json={"access_token": "ghu_user_token"} if ok else {"error": "bad_verification_code"})
        if url.path == "/user" and auth == "Bearer ghu_user_token":
            return httpx.Response(200, json={"id": 7, "login": "octocat"})
        if url.path == "/user/installations" and auth == "Bearer ghu_user_token":
            return httpx.Response(200, json={"total_count": 1, "installations": [inst()]})
        if url.path == f"/app/installations/{INSTALL_ID}/access_tokens":
            verify_jwt(request)
            if state["uninstalled"]:
                return httpx.Response(404)
            state["token_requests"] += 1
            exp = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            return httpx.Response(201, json={"token": f"ghs_inst_{state['token_requests']}", "expires_at": exp,
                                             "permissions": state["installation_permissions"]})
        if url.path == f"/app/installations/{INSTALL_ID}":
            verify_jwt(request)
            return httpx.Response(200, json=inst())
        if auth.startswith("Bearer ghs_inst_"):
            if url.path == "/installation/repositories":
                return httpx.Response(200, json={"total_count": 2, "repositories": [
                    {"full_name": "octo-org/secret", "owner": {"login": "octo-org"}, "private": True, "language": "Python",
                     "description": "private service", "default_branch": "main"},
                    {"full_name": "octo-org/lib", "owner": {"login": "octo-org"}, "private": False, "language": "Go",
                     "description": "public library", "default_branch": "main"}]})
            if url.path == "/repos/octo-org/secret":
                return httpx.Response(200, json={"full_name": "octo-org/secret", "private": True})
        return httpx.Response(404)

    monkeypatch.setattr(github_app, "TRANSPORT", httpx.MockTransport(handle))
    return state


def _link(u, gh_app):
    url = u.post(f"{V1}/workspaces/{u.ws}/github/app/link").json()["url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    r = u.get(f"{V1}/github/app/callback", params={"code": "good", "state": state}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return u.get(f"{V1}/workspaces/{u.ws}/github/installations").json()[0]


def test_github_app_not_configured(account):
    u = account()
    assert u.get(f"{V1}/github/app/status").json()["configured"] is False
    r = u.post(f"{V1}/workspaces/{u.ws}/github/app/install")
    assert r.status_code == 503 and "GITHUB_APP_PRIVATE_KEY_FILE" in r.json()["detail"]


def test_app_jwt_is_rs256_signed_with_short_expiry(gh_app):
    token = github_app.app_jwt(now=1_700_000_000)
    head, payload, _sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert json.loads(base64.urlsafe_b64decode(head + "==")) == {"alg": "RS256", "typ": "JWT"}
    assert claims == {"iat": 1_699_999_940, "exp": 1_700_000_540, "iss": "12345"}


def test_install_setup_and_link_flow_verifies_access_with_github(account, gh_app):
    u, member = account(), account()
    u.post(f"{V1}/workspaces/{u.ws}/members", json={"email": member.email, "role": "member"})
    assert member.post(f"{V1}/workspaces/{u.ws}/github/app/install").status_code == 403
    start = u.post(f"{V1}/workspaces/{u.ws}/github/app/install").json()["url"]
    assert start.startswith("https://github.com/apps/devfactory-test/installations/new?state=")
    state = parse_qs(urlparse(start).query)["state"][0]
    # GitHub's setup redirect: nothing is linked, the user is sent to authorise with the same state
    setup = u.get(f"{V1}/github/app/setup", params={"state": state, "installation_id": INSTALL_ID, "setup_action": "install"},
                  follow_redirects=False)
    assert setup.status_code == 303 and parse_qs(urlparse(setup.headers["location"]).query)["state"] == [state]
    assert u.get(f"{V1}/workspaces/{u.ws}/github/installations").json() == []
    # an installation id the user cannot access on GitHub is refused
    refused = u.get(f"{V1}/github/app/callback", params={"code": "good", "state": state, "installation_id": 999})
    assert refused.status_code == 403
    inst = _link(u, gh_app)
    assert inst["account"] == "octo-org" and inst["account_type"] == "Organization" and inst["status"] == "active"
    assert inst["summary"]["connection"] == "read-only" and inst["summary"]["write_code"] is False
    assert inst["manage_url"].endswith(f"/organizations/octo-org/settings/installations/{INSTALL_ID}")
    assert u.get(f"{V1}/github/status").json()["login"] == "octocat"
    # another workspace sees nothing
    other = account()
    assert other.get(f"{V1}/workspaces/{u.ws}/github/installations").status_code == 404


def test_repository_browser_tokens_are_cached_and_never_exposed(account, gh_app):
    u = account()
    inst = _link(u, gh_app)
    r = u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories")
    assert r.status_code == 200 and "ghs_inst" not in r.text and "ghu_user" not in r.text
    assert [x["full_name"] for x in r.json()["repositories"]] == ["octo-org/secret", "octo-org/lib"]
    priv = u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories", params={"visibility": "private"}).json()
    assert [x["full_name"] for x in priv["repositories"]] == ["octo-org/secret"]
    lang = u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories", params={"language": "go", "q": "lib"}).json()
    assert [x["full_name"] for x in lang["repositories"]] == ["octo-org/lib"]
    assert gh_app["token_requests"] == 1  # cached across calls
    with session_scope() as db:
        row = db.get(GithubInstallation, inst["id"])
        assert "ghs_inst" not in row.token_encrypted
        row.token_expires_at = utcnow() + timedelta(minutes=2)  # inside the refresh margin
    u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories")
    assert gh_app["token_requests"] == 2


def test_private_import_through_installation(account, gh_app):
    from app.saas.repo_jobs import repo_token

    u = account()
    inst = _link(u, gh_app)
    denied = u.post(f"{V1}/workspaces/{u.ws}/repositories", json={"url": "https://github.com/octo-org/denied", "installation_id": inst["id"]})
    assert denied.status_code in (403, 409)
    ok = u.post(f"{V1}/workspaces/{u.ws}/repositories", json={"url": "https://github.com/octo-org/secret", "installation_id": inst["id"]}).json()
    repo = ok["repository"]
    assert repo["visibility"] == "private" and repo["source"] == "github" and repo["installation_id"] == inst["id"]
    with session_scope() as db:
        assert repo_token(db, db.get(ConnectedRepository, repo["id"])).startswith("ghs_inst_")
        db.query(type(db.get(ConnectedRepository, repo["id"]))).filter_by(id=repo["id"]).delete()  # do not clone in tests
    other = account()
    r = other.post(f"{V1}/workspaces/{other.ws}/repositories", json={"url": "https://github.com/octo-org/secret", "installation_id": inst["id"]})
    assert r.status_code == 404  # another workspace cannot use this installation


def test_webhook_signature_and_uninstall(account, gh_app):
    from fastapi.testclient import TestClient

    from app.main import app

    u = account()
    inst = _link(u, gh_app)
    body = json.dumps({"action": "deleted", "installation": {"id": INSTALL_ID}}).encode()
    c = TestClient(app)
    assert c.post(f"{V1}/github/webhook", content=body, headers={"x-github-event": "installation",
                                                                  "x-hub-signature-256": "sha256=" + "0" * 64}).status_code == 401
    sig = "sha256=" + hmac.new(b"hook-secret", body, hashlib.sha256).hexdigest()
    r = c.post(f"{V1}/github/webhook", content=body, headers={"x-github-event": "installation", "x-hub-signature-256": sig})
    assert r.status_code == 202 and r.json()["installations"] >= 1  # every workspace linked to it
    listed = u.get(f"{V1}/workspaces/{u.ws}/github/installations").json()[0]
    assert listed["status"] == "removed"
    r = u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories")
    assert r.status_code == 409 and "removed" in r.json()["detail"]


def test_uninstalled_on_github_marks_installation_removed(account, gh_app):
    u = account()
    inst = _link(u, gh_app)
    gh_app["uninstalled"] = True
    r = u.get(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}/repositories")
    assert r.status_code == 409 and "uninstalled" in r.json()["detail"]
    assert u.delete(f"{V1}/workspaces/{u.ws}/github/installations/{inst['id']}").json()["unlinked"] == inst["id"]


# --------------------------------------------------------------------------- development tasks


def test_dev_task_lifecycle_and_rules(account, small_repo):
    u, other = account(), account()
    repo_id = _imported(u, small_repo)
    base = f"{V1}/workspaces/{u.ws}/dev-tasks"
    bad = u.post(base, json={"repository_id": repo_id, "title": "Add bye", "related_files": ["src/missing.py"]})
    assert bad.status_code == 422 and "src/missing.py" in bad.json()["detail"]
    t = u.post(base, json={"repository_id": repo_id, "title": "Add greeting option", "priority": "high",
                           "labels": ["Feature", "feature", "cli"], "related_files": ["src/app.py"],
                           "acceptance_criteria": ["hello() accepts a name", "", "existing output unchanged"]}).json()
    assert t["key"] == "DF-1" and t["status"] == "backlog" and t["starting_commit"] == small_repo["second"]
    assert t["labels"] == ["feature", "cli"] and [c["id"] for c in t["acceptance_criteria"]] == ["AC-1", "AC-2"]
    assert t["test_status"] == "not_run" and t["events"][0]["kind"] == "created"
    t2 = u.post(base, json={"repository_id": repo_id, "title": "Second task", "starting_commit": small_repo["first"][:10]}).json()
    assert t2["key"] == "DF-2" and t2["starting_commit"] == small_repo["first"]
    assert u.patch(f"{V1}/dev-tasks/{t['id']}", json={"status": "ai_running"}).status_code == 409
    assert u.patch(f"{V1}/dev-tasks/{t['id']}", json={"status": "shipped"}).status_code == 422
    moved = u.patch(f"{V1}/dev-tasks/{t['id']}", json={"status": "in_progress", "test_status": "passed"}).json()
    assert moved["status"] == "in_progress" and moved["test_status"] == "not_run"  # tests are never self-reported
    assert moved["events"][-1] == {**moved["events"][-1], "kind": "status_changed", "details": {"status": ["backlog", "in_progress"]}}
    assert u.patch(f"{V1}/dev-tasks/{t['id']}", json={"assignee_user_id": other.me["id"]}).status_code == 422
    assigned = u.patch(f"{V1}/dev-tasks/{t['id']}", json={"assignee_user_id": u.me["id"]}).json()
    assert assigned["assignee"]["id"] == u.me["id"]
    assert len(u.post(f"{V1}/dev-tasks/{t['id']}/comments", json={"text": "starting"}).json()["events"]) == 4
    listing = u.get(base, params={"status": "in_progress"}).json()
    assert [x["key"] for x in listing["tasks"]] == ["DF-1"] and "ai_running" in listing["reserved_statuses"]
    assert other.get(f"{V1}/dev-tasks/{t['id']}").status_code == 404
    assert other.post(f"{V1}/workspaces/{other.ws}/dev-tasks", json={"repository_id": repo_id, "title": "steal"}).status_code == 404


# --------------------------------------------------------------------------- approvals


def _with_installation(repo_id: int, workspace_id: int, contents: str = "write") -> None:
    with session_scope() as db:
        inst = GithubInstallation(workspace_id=workspace_id, github_installation_id=777000 + repo_id, account_login="o",
                                  permissions={"contents": contents, "pull_requests": "write"}, status="active")
        db.add(inst)
        db.flush()
        db.get(ConnectedRepository, repo_id).installation_id = inst.id


def _gate(u_email: str, repo_id: int, action: str, branch: str, sha: str):
    from app.saas.models import User

    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == u_email))
        return require_approval(db, user=user, repo=db.get(ConnectedRepository, repo_id), action=action,
                                target_branch=branch, subject_hash=sha).id


def test_approval_gate(account, small_repo):
    u = account()
    repo_id = _imported(u, small_repo)
    sha = small_repo["second"]
    grant = lambda **kw: u.post(f"{V1}/repositories/{repo_id}/approvals", json={  # noqa: E731
        "action": "push", "target_branch": "devfactory/df-1", "subject_hash": sha, **kw})
    # without a GitHub App installation granting write access, nothing can execute
    g = grant().json()
    assert g["executable"] is False and "installation" in g["blocked_by"]
    with pytest.raises(ApprovalDenied):
        _gate(u.email, repo_id, "push", "devfactory/df-1", sha)
    _with_installation(repo_id, u.ws)
    assert grant(target_branch="main").status_code == 403  # never the default branch
    assert grant(subject_hash="abc").status_code == 422
    with pytest.raises(ApprovalDenied):  # wrong hash
        _gate(u.email, repo_id, "push", "devfactory/df-1", "f" * 40)
    a = _gate(u.email, repo_id, "push", "devfactory/df-1", sha)  # uses the earlier approval once
    with pytest.raises(ApprovalDenied):  # consumed
        _gate(u.email, repo_id, "push", "devfactory/df-1", sha)
    with session_scope() as db:
        assert db.get(Approval, a).status == "used"
    fresh = grant().json()
    assert fresh["executable"] is True
    assert u.post(f"{V1}/approvals/{fresh['id']}/revoke").json()["status"] == "revoked"
    with pytest.raises(ApprovalDenied):
        _gate(u.email, repo_id, "push", "devfactory/df-1", sha)
    expired = grant().json()
    with session_scope() as db:
        db.get(Approval, expired["id"]).expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(ApprovalDenied):
        _gate(u.email, repo_id, "push", "devfactory/df-1", sha)
    statuses = {x["id"]: x["status"] for x in u.get(f"{V1}/workspaces/{u.ws}/approvals").json()}
    assert statuses[expired["id"]] == "expired" and statuses[fresh["id"]] == "revoked"


def test_approval_respects_installed_permissions_and_roles(account, small_repo):
    owner, member = account(), account()
    owner.post(f"{V1}/workspaces/{owner.ws}/members", json={"email": member.email, "role": "member"})
    repo_id = _imported(owner, small_repo)
    _with_installation(repo_id, owner.ws, contents="read")
    sha = small_repo["second"]
    g = member.post(f"{V1}/repositories/{repo_id}/approvals", json={"action": "push", "target_branch": "feat/x", "subject_hash": sha}).json()
    assert g["executable"] is False and "contents=read" in g["blocked_by"]
    with pytest.raises(ApprovalDenied):
        _gate(member.email, repo_id, "push", "feat/x", sha)
    merge = member.post(f"{V1}/repositories/{repo_id}/approvals", json={"action": "merge", "target_branch": "feat/x", "subject_hash": sha})
    assert merge.status_code == 403  # level 5 needs an admin


# --------------------------------------------------------------------------- compare


def test_commit_compare(account, small_repo):
    u = account()
    repo_id = _imported(u, small_repo)
    one = u.get(f"{V1}/repositories/{repo_id}/compare", params={"head": small_repo["second"]}).json()
    assert one["base"] == small_repo["first"] and one["head_info"]["subject"] == "second"
    assert one["files"] == [{"path": "src/app.py", "added": 5, "removed": 1, "binary": False}]
    assert "+def bye():" in one["patch"] and one["untrusted"] is True
    root = u.get(f"{V1}/repositories/{repo_id}/compare", params={"head": small_repo["first"]}).json()
    assert {f["path"] for f in root["files"]} == {"README.md", "src/app.py"}
    both = u.get(f"{V1}/repositories/{repo_id}/compare", params={"base": small_repo["first"], "head": "main"}).json()
    assert both["head"] == small_repo["second"]
    assert u.get(f"{V1}/repositories/{repo_id}/compare", params={"head": "--output=/tmp/x"}).status_code == 422
