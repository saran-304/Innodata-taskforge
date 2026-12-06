"""/api/v1/github: OAuth connection (least privilege) and repository listing.

* Public access asks for ``read:user`` only (public repositories need no scope).
* Private access is requested only when the user opts in. GitHub OAuth Apps can
  only grant ``repo`` for private repositories (read and write); TaskForge never
  pushes, and a GitHub App with read-only "Contents" permission is the planned
  least-privilege upgrade (SECURITY.md).
* Tokens are encrypted at rest and never sent to the browser.
"""

from __future__ import annotations

import logging
from datetime import timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.saas import config as cfg
from app.saas import ratelimit, security
from app.saas.db import get_db
from app.saas.deps import audit, require_user
from app.saas.models import GithubConnection, OAuthState, User, utcnow

router = APIRouter(prefix="/api/v1/github", tags=["github"])
LOGGER = logging.getLogger("taskforge.github")
SCOPES = {"public": "read:user", "private": "read:user repo"}
STATE_TTL = timedelta(minutes=10)
# Tests replace this with httpx.MockTransport; production uses the network.
TRANSPORT: httpx.BaseTransport | None = None


def _client() -> httpx.Client:
    return httpx.Client(transport=TRANSPORT, timeout=20, headers={"accept": "application/json",
                                                                  "user-agent": "TaskForge-AI"})


def _require_configured() -> None:
    if not cfg.CONFIG.github_oauth_configured:
        raise HTTPException(status_code=503, detail="GitHub OAuth is not configured on this server "
                                                    "(set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET)")


def _token_for(db: Session, user: User) -> tuple[GithubConnection, str]:
    conn = db.scalar(select(GithubConnection).where(GithubConnection.user_id == user.id))
    if conn is None:
        raise HTTPException(status_code=404, detail="GitHub is not connected")
    try:
        return conn, security.decrypt(conn.token_encrypted)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/status")
def status(user: User = Depends(require_user), db: Session = Depends(get_db)):
    conn = db.scalar(select(GithubConnection).where(GithubConnection.user_id == user.id))
    return {
        "oauth_configured": cfg.CONFIG.github_oauth_configured,
        "connected": conn is not None,
        "login": conn.login if conn else None,
        "scopes": conn.scopes if conn else None,
        "private_access": bool(conn and "repo" in conn.scopes.split(",")) if conn else False,
    }


@router.post("/connect", dependencies=[Depends(ratelimit.limit("gh-connect", 20, 600))])
def connect(access: str = "public", user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Return the GitHub authorization URL; the browser navigates to it."""
    _require_configured()
    if access not in SCOPES:
        raise HTTPException(status_code=422, detail="access must be 'public' or 'private'")
    state = security.new_token()
    db.execute(delete(OAuthState).where(OAuthState.user_id == user.id))
    db.add(OAuthState(user_id=user.id, state_hash=security.token_hash(state), scope=SCOPES[access], expires_at=utcnow() + STATE_TTL))
    db.commit()
    params = {
        "client_id": cfg.CONFIG.github_client_id,
        "redirect_uri": f"{cfg.CONFIG.public_base_url}/api/v1/github/callback",
        "scope": SCOPES[access],
        "state": state,
        "allow_signup": "false",
    }
    return {"authorize_url": f"{cfg.CONFIG.github_web}/login/oauth/authorize?{urlencode(params)}", "scope": SCOPES[access]}


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "",
             user: User = Depends(require_user), db: Session = Depends(get_db)):
    _require_configured()
    if error:
        return RedirectResponse("/app#/settings?github=denied", status_code=303)
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == security.token_hash(state or "-")))
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row and row.expires_at.tzinfo is None else (row.expires_at if row else None)
    if row is None or row.user_id != user.id or expires < utcnow() or not code:
        raise HTTPException(status_code=400, detail="invalid or expired OAuth state; start the connection again")
    db.delete(row)
    with _client() as http:
        tok = http.post(f"{cfg.CONFIG.github_web}/login/oauth/access_token", data={
            "client_id": cfg.CONFIG.github_client_id, "client_secret": cfg.CONFIG.github_client_secret,
            "code": code, "redirect_uri": f"{cfg.CONFIG.public_base_url}/api/v1/github/callback"})
        data = tok.json() if tok.headers.get("content-type", "").startswith("application/json") else {}
        access_token = data.get("access_token")
        if tok.status_code != 200 or not access_token:
            db.commit()
            raise HTTPException(status_code=502, detail=f"GitHub token exchange failed: {data.get('error', tok.status_code)}")
        me = http.get(f"{cfg.CONFIG.github_api}/user", headers={"authorization": f"Bearer {access_token}"})
        if me.status_code != 200:
            raise HTTPException(status_code=502, detail=f"GitHub /user failed: HTTP {me.status_code}")
        profile = me.json()
    conn = db.scalar(select(GithubConnection).where(GithubConnection.user_id == user.id))
    if conn is None:
        conn = GithubConnection(user_id=user.id, github_user_id=int(profile["id"]), login=profile["login"], token_encrypted="")
        db.add(conn)
    conn.github_user_id, conn.login = int(profile["id"]), str(profile["login"])[:100]
    conn.scopes = (data.get("scope") or "")[:255]
    conn.token_encrypted = security.encrypt(access_token)
    audit(db, request, "github.connected", user=user, target_type="github", target_id=conn.login, details={"scopes": conn.scopes})
    db.commit()
    return RedirectResponse("/app#/settings?github=connected", status_code=303)


@router.delete("/connection")
def disconnect(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    conn, token = _token_for(db, user)
    revoked = False
    if cfg.CONFIG.github_oauth_configured:
        try:  # best effort: revoke the grant at GitHub as well
            with _client() as http:
                r = http.request("DELETE", f"{cfg.CONFIG.github_api}/applications/{cfg.CONFIG.github_client_id}/grant",
                                 auth=(cfg.CONFIG.github_client_id, cfg.CONFIG.github_client_secret), json={"access_token": token})
                revoked = r.status_code == 204
        except httpx.HTTPError:
            LOGGER.warning("GitHub grant revocation failed")
    db.delete(conn)
    audit(db, request, "github.disconnected", user=user, target_type="github", target_id=conn.login, details={"revoked_at_github": revoked})
    db.commit()
    return {"disconnected": True, "revoked_at_github": revoked}


@router.get("/repos")
def list_repos(page: int = 1, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Repositories the connected account can access (GitHub decides visibility)."""
    _conn, token = _token_for(db, user)
    page = max(1, min(page, 50))
    with _client() as http:
        r = http.get(f"{cfg.CONFIG.github_api}/user/repos", params={"per_page": 50, "page": page, "sort": "updated"},
                     headers={"authorization": f"Bearer {token}"})
    if r.status_code == 401:
        raise HTTPException(status_code=401, detail="the GitHub token was revoked or expired; reconnect GitHub")
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail=f"GitHub API error: HTTP {r.status_code}")
    return [
        {"full_name": x["full_name"], "private": x.get("private", False), "default_branch": x.get("default_branch"),
         "html_url": x.get("html_url"), "description": (x.get("description") or "")[:200], "updated_at": x.get("updated_at"),
         "language": x.get("language")}
        for x in r.json()
    ]
