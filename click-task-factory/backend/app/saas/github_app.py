"""GitHub App service: app JWT, installation tokens, installation and repository API calls.

Security model
* The App's private key is read from a file outside the repository (GITHUB_APP_PRIVATE_KEY_FILE)
  and is only used here, server-side, to sign short-lived (9 minute) app JWTs.
* Installation access tokens (1 hour, issued by GitHub) are cached encrypted in the database,
  are refreshed 5 minutes before expiry, and are never returned to the browser.
* An installation is linked to a workspace only after GitHub confirms, with the user's own
  user-to-server token, that the user can access that installation.
* GitHub decides which repositories an installation can reach (all or selected). DEVFACTORY
  never asks for more than the App's installed permissions.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.saas import config as cfg
from app.saas import security
from app.saas.models import GithubInstallation, utcnow

# Tests replace this with httpx.MockTransport; production uses the network.
TRANSPORT: httpx.BaseTransport | None = None
API_VERSION = "2022-11-28"
REFRESH_MARGIN = timedelta(minutes=5)


class GithubAppError(RuntimeError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def app_jwt(now: float | None = None) -> str:
    """RS256 JWT identifying the App (iat backdated 60 s for clock drift, 9 minute lifetime)."""
    c = cfg.CONFIG
    if not c.github_app_configured:
        raise GithubAppError("the GitHub App is not configured on this server", 503)
    now = int(now if now is not None else time.time())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(c.github_app_id)}, separators=(",", ":")).encode())
    key = serialization.load_pem_private_key(c.github_app_private_key.encode(), password=None)
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(signature)}"


def client() -> httpx.Client:
    return httpx.Client(transport=TRANSPORT, timeout=20, headers={
        "accept": "application/vnd.github+json", "x-github-api-version": API_VERSION, "user-agent": "DEVFACTORY"})


def _check(r: httpx.Response, what: str) -> httpx.Response:
    if r.status_code in (401, 403, 404):
        raise GithubAppError(f"GitHub refused {what} (HTTP {r.status_code})", 409 if r.status_code == 404 else 403)
    if r.status_code >= 300:
        raise GithubAppError(f"GitHub error during {what} (HTTP {r.status_code})")
    return r


def install_url(state: str) -> str:
    return f"{cfg.CONFIG.github_web}/apps/{cfg.CONFIG.github_app_slug}/installations/new?state={state}"


def authorize_url(state: str) -> str:
    from urllib.parse import urlencode

    return f"{cfg.CONFIG.github_web}/login/oauth/authorize?" + urlencode({
        "client_id": cfg.CONFIG.github_app_client_id, "state": state,
        "redirect_uri": f"{cfg.CONFIG.public_base_url}/api/v1/github/app/callback"})


def exchange_code(code: str) -> str:
    """Exchange an authorization code for a user-to-server token (used once, to verify access)."""
    c = cfg.CONFIG
    with client() as http:
        r = http.post(f"{c.github_web}/login/oauth/access_token", headers={"accept": "application/json"}, data={
            "client_id": c.github_app_client_id, "client_secret": c.github_app_client_secret, "code": code,
            "redirect_uri": f"{c.public_base_url}/api/v1/github/app/callback"})
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or not data.get("access_token"):
        raise GithubAppError(f"GitHub authorization failed: {data.get('error', r.status_code)}")
    return data["access_token"]


def user_and_installations(user_token: str) -> tuple[dict, list[dict]]:
    """The GitHub user, and the installations of this App that the user can access."""
    auth = {"authorization": f"Bearer {user_token}"}
    with client() as http:
        me = _check(http.get(f"{cfg.CONFIG.github_api}/user", headers=auth), "reading the user").json()
        out, page = [], 1
        while page <= 10:
            r = _check(http.get(f"{cfg.CONFIG.github_api}/user/installations", headers=auth,
                                params={"per_page": 100, "page": page}), "listing installations").json()
            out += r.get("installations", [])
            if len(out) >= r.get("total_count", 0) or not r.get("installations"):
                break
            page += 1
    return me, out


def installation_details(github_installation_id: int) -> dict:
    with client() as http:
        return _check(http.get(f"{cfg.CONFIG.github_api}/app/installations/{int(github_installation_id)}",
                               headers={"authorization": f"Bearer {app_jwt()}"}), "reading the installation").json()


def apply_details(inst: GithubInstallation, data: dict) -> None:
    account = data.get("account") or {}
    inst.account_login = str(account.get("login", inst.account_login or ""))[:100]
    inst.account_type = str(account.get("type", inst.account_type or "User"))[:32]
    inst.repository_selection = str(data.get("repository_selection", inst.repository_selection or "selected"))[:16]
    inst.permissions = {str(k): str(v) for k, v in (data.get("permissions") or {}).items()}
    inst.status = "suspended" if data.get("suspended_at") else "active"
    inst.last_synced_at = utcnow()


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def installation_token(db, inst: GithubInstallation) -> str:
    """A valid installation access token (cached encrypted; refreshed before expiry)."""
    if inst.status != "active":
        raise GithubAppError(f"the GitHub installation for {inst.account_login} is {inst.status}", 409)
    expires = _aware(inst.token_expires_at)
    if inst.token_encrypted and expires and expires - REFRESH_MARGIN > utcnow():
        return security.decrypt(inst.token_encrypted)
    with client() as http:
        r = http.post(f"{cfg.CONFIG.github_api}/app/installations/{int(inst.github_installation_id)}/access_tokens",
                      headers={"authorization": f"Bearer {app_jwt()}"})
    if r.status_code == 404:
        inst.status, inst.token_encrypted, inst.token_expires_at = "removed", "", None
        db.commit()
        raise GithubAppError("the GitHub App was uninstalled from this account; reinstall it to continue", 409)
    if r.status_code == 403:
        inst.status = "suspended"
        db.commit()
        raise GithubAppError("the GitHub installation is suspended", 409)
    data = _check(r, "issuing an installation token").json()
    inst.token_encrypted = security.encrypt(data["token"])
    inst.token_expires_at = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
    if data.get("permissions"):
        inst.permissions = {str(k): str(v) for k, v in data["permissions"].items()}
    db.commit()
    return data["token"]


def installation_repositories(db, inst: GithubInstallation, page: int = 1) -> dict:
    token = installation_token(db, inst)
    with client() as http:
        r = _check(http.get(f"{cfg.CONFIG.github_api}/installation/repositories",
                            headers={"authorization": f"Bearer {token}"}, params={"per_page": 100, "page": page}),
                   "listing repositories").json()
    return {"total_count": r.get("total_count", 0), "repositories": r.get("repositories", [])}


def repository(db, inst: GithubInstallation, owner: str, name: str) -> dict:
    """Confirm the installation can read this repository (authorisation check before import)."""
    token = installation_token(db, inst)
    with client() as http:
        return _check(http.get(f"{cfg.CONFIG.github_api}/repos/{owner}/{name}", headers={"authorization": f"Bearer {token}"}),
                      f"access to {owner}/{name}").json()


def permission_summary(permissions: dict) -> dict:
    """What the installed permissions allow, mapped to DEVFACTORY permission levels."""
    p = permissions or {}
    contents = p.get("contents")
    return {
        "read_code": contents in ("read", "write"),
        "write_code": contents == "write",           # level 3: branches and pushes (still needs approvals)
        "pull_requests": p.get("pull_requests") == "write",  # level 4
        "issues": p.get("issues"),
        "checks": p.get("checks"),
        "administration": p.get("administration"),  # never requested by DEVFACTORY
        "connection": "development" if contents == "write" else ("read-only" if contents == "read" else "metadata only"),
    }


def verify_webhook(body: bytes, signature: str | None) -> bool:
    secret = cfg.CONFIG.github_app_webhook_secret
    if not secret or not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature[7:])
