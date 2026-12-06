"""/api/v1: GitHub App installations linked to workspaces, authorised repository browsing, webhooks.

Flow
1. A workspace admin starts an installation (``…/github/app/install``) or links installations
   that already exist (``…/github/app/link``). Both carry a single-use, hashed, 10-minute state.
2. GitHub returns to ``/api/v1/github/app/setup`` (installation finished) or
   ``/api/v1/github/app/callback`` (user authorised). The installation id in a redirect is never
   trusted on its own: GitHub is asked, with the user's own token, which installations that user
   can access, and only those are linked.
3. Repositories are listed and imported with short-lived installation tokens, server-side only.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.saas import config as cfg
from app.saas import github_app, ratelimit, security
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import ConnectedRepository, GithubConnection, GithubInstallation, OAuthState, User, utcnow

router = APIRouter(prefix="/api/v1", tags=["github-app"])
LOGGER = logging.getLogger("devfactory.github_app")
STATE_TTL = timedelta(minutes=10)


def _configured() -> None:
    if not cfg.CONFIG.github_app_configured:
        raise HTTPException(status_code=503, detail="the GitHub App is not configured on this server (set GITHUB_APP_ID, "
                            "GITHUB_APP_SLUG, GITHUB_APP_CLIENT_ID, GITHUB_APP_CLIENT_SECRET, GITHUB_APP_PRIVATE_KEY_FILE)")


def _err(exc: github_app.GithubAppError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


def _new_state(db: Session, user: User, workspace_id: int) -> str:
    state = security.new_token()
    db.execute(delete(OAuthState).where(OAuthState.user_id == user.id, OAuthState.scope.like("app:%")))
    db.add(OAuthState(user_id=user.id, state_hash=security.token_hash(state), scope=f"app:{workspace_id}",
                      expires_at=utcnow() + STATE_TTL))
    db.commit()
    return state


def manage_url(inst: GithubInstallation) -> str:
    web = cfg.CONFIG.github_web
    if inst.account_type == "Organization":
        return f"{web}/organizations/{inst.account_login}/settings/installations/{inst.github_installation_id}"
    return f"{web}/settings/installations/{inst.github_installation_id}"


def installation_payload(inst: GithubInstallation) -> dict:
    return {
        "id": inst.id, "github_installation_id": inst.github_installation_id, "account": inst.account_login,
        "account_type": inst.account_type, "repository_selection": inst.repository_selection, "status": inst.status,
        "permissions": inst.permissions, "summary": github_app.permission_summary(inst.permissions),
        "last_synced_at": inst.last_synced_at.isoformat() if inst.last_synced_at else None,
        "manage_url": manage_url(inst),
    }


@router.get("/github/app/status")
def app_status(user: User = Depends(require_user)):
    c = cfg.CONFIG
    return {"configured": c.github_app_configured, "slug": c.github_app_slug if c.github_app_configured else None,
            "webhook_configured": bool(c.github_app_webhook_secret)}


@router.post("/workspaces/{workspace_id}/github/app/install", dependencies=[Depends(ratelimit.limit("gh-app", 20, 600))])
def start_install(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _configured()
    require_role(db, user, workspace_id, "admin")
    return {"url": github_app.install_url(_new_state(db, user, workspace_id))}


@router.post("/workspaces/{workspace_id}/github/app/link", dependencies=[Depends(ratelimit.limit("gh-app", 20, 600))])
def start_link(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    _configured()
    require_role(db, user, workspace_id, "admin")
    return {"url": github_app.authorize_url(_new_state(db, user, workspace_id))}


def _take_state(db: Session, user: User, state: str, consume: bool) -> int:
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == security.token_hash(state or "-")))
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row and row.expires_at.tzinfo is None else (row.expires_at if row else None)
    if row is None or row.user_id != user.id or not row.scope.startswith("app:") or expires < utcnow():
        raise HTTPException(status_code=400, detail="invalid or expired GitHub state; start again from Settings")
    workspace_id = int(row.scope[4:])
    if consume:
        db.delete(row)
        db.commit()
    require_role(db, user, workspace_id, "admin")
    return workspace_id


@router.get("/github/app/setup")
def setup(state: str = "", installation_id: int | None = None, setup_action: str = "",
          user: User = Depends(require_user), db: Session = Depends(get_db)):
    """GitHub's post-installation redirect. Nothing is linked here: the user is sent to authorise,
    so GitHub itself confirms which installations the user can access."""
    _configured()
    _take_state(db, user, state, consume=False)
    return RedirectResponse(github_app.authorize_url(state), status_code=303)


@router.get("/github/app/callback")
def callback(request: Request, code: str = "", state: str = "", installation_id: int | None = None,
             setup_action: str = "", error: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    _configured()
    if error:
        return RedirectResponse("/app#/settings/github?github=denied", status_code=303)
    workspace_id = _take_state(db, user, state, consume=True)
    if not code:
        raise HTTPException(status_code=400, detail="GitHub did not return an authorization code")
    try:
        user_token = github_app.exchange_code(code)
        me, installations = github_app.user_and_installations(user_token)
    except github_app.GithubAppError as exc:
        raise _err(exc)
    accessible = {int(i["id"]): i for i in installations}
    if installation_id is not None and int(installation_id) not in accessible:
        audit(db, request, "github_app.link_refused", user=user, workspace_id=workspace_id, target_type="github_installation",
              target_id=installation_id, details={"reason": "not accessible to this GitHub user"})
        db.commit()
        raise HTTPException(status_code=403, detail="that installation is not accessible to your GitHub account")
    chosen = [accessible[int(installation_id)]] if installation_id is not None else list(accessible.values())
    linked = []
    for data in chosen:
        inst = db.scalar(select(GithubInstallation).where(GithubInstallation.workspace_id == workspace_id,
                                                          GithubInstallation.github_installation_id == int(data["id"])))
        if inst is None:
            inst = GithubInstallation(workspace_id=workspace_id, github_installation_id=int(data["id"]),
                                      account_login="", linked_by=user.id)
            db.add(inst)
        github_app.apply_details(inst, data)
        linked.append(inst.account_login)
    conn = db.scalar(select(GithubConnection).where(GithubConnection.user_id == user.id))
    if conn is None:
        conn = GithubConnection(user_id=user.id, github_user_id=int(me["id"]), login=str(me["login"])[:100], token_encrypted="")
        db.add(conn)
    conn.github_user_id, conn.login = int(me["id"]), str(me["login"])[:100]
    if not conn.scopes:  # keep an OAuth-App token if one exists; otherwise remember the App user token
        conn.scopes = "github-app"
        conn.token_encrypted = security.encrypt(user_token)
    audit(db, request, "github_app.linked", user=user, workspace_id=workspace_id, target_type="github_installation",
          target_id=",".join(str(d["id"]) for d in chosen), details={"accounts": linked, "github_login": conn.login,
                                                                    "setup_action": setup_action or "authorize"})
    db.commit()
    return RedirectResponse(f"/app#/settings/github?github=linked&count={len(linked)}", status_code=303)


@router.get("/workspaces/{workspace_id}/github/installations")
def list_installations(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(GithubInstallation).where(GithubInstallation.workspace_id == workspace_id)
                      .order_by(GithubInstallation.id)).all()
    return [installation_payload(i) for i in rows]


def _installation(db: Session, user: User, workspace_id: int, inst_id: int, minimum: str = "member") -> GithubInstallation:
    require_role(db, user, workspace_id, minimum)
    inst = db.get(GithubInstallation, inst_id)
    if inst is None or inst.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="installation not found")
    return inst


@router.get("/workspaces/{workspace_id}/github/installations/{inst_id}/repositories",
            dependencies=[Depends(ratelimit.limit("gh-repos", 60, 60))])
def installation_repositories(workspace_id: int, inst_id: int, page: int = 1, q: str = "", owner: str = "",
                              language: str = "", visibility: str = "", user: User = Depends(require_user),
                              db: Session = Depends(get_db)):
    """One page (100) of the repositories GitHub lets this installation reach; filters apply to that page."""
    inst = _installation(db, user, workspace_id, inst_id)
    page = max(1, min(page, 100))
    try:
        data = github_app.installation_repositories(db, inst, page)
    except github_app.GithubAppError as exc:
        raise _err(exc)
    imported = set(db.scalars(select(ConnectedRepository.full_name).where(ConnectedRepository.workspace_id == workspace_id)))
    q, owner, language = q.strip().lower(), owner.strip().lower(), language.strip().lower()
    rows = []
    for r in data["repositories"]:
        vis = "private" if r.get("private") else "public"
        if q and q not in r["full_name"].lower() and q not in (r.get("description") or "").lower():
            continue
        if owner and r["owner"]["login"].lower() != owner:
            continue
        if language and (r.get("language") or "").lower() != language:
            continue
        if visibility in ("public", "private") and vis != visibility:
            continue
        rows.append({"full_name": r["full_name"], "owner": r["owner"]["login"], "visibility": vis,
                     "description": (r.get("description") or "")[:300], "language": r.get("language"),
                     "default_branch": r.get("default_branch"), "updated_at": r.get("updated_at"),
                     "html_url": r.get("html_url"), "imported": r["full_name"] in imported})
    return {"page": page, "per_page": 100, "total_count": data["total_count"],
            "has_more": page * 100 < data["total_count"], "repositories": rows}


@router.post("/workspaces/{workspace_id}/github/installations/{inst_id}/sync")
def sync_installation(workspace_id: int, inst_id: int, request: Request, user: User = Depends(require_user),
                      db: Session = Depends(get_db)):
    _configured()
    inst = _installation(db, user, workspace_id, inst_id, "admin")
    try:
        github_app.apply_details(inst, github_app.installation_details(inst.github_installation_id))
    except github_app.GithubAppError as exc:
        if exc.status == 409:  # 404 from GitHub: uninstalled
            inst.status, inst.token_encrypted, inst.token_expires_at = "removed", "", None
            db.commit()
        raise _err(exc)
    audit(db, request, "github_app.synced", user=user, workspace_id=workspace_id, target_type="github_installation",
          target_id=inst.github_installation_id, details={"status": inst.status})
    db.commit()
    return installation_payload(inst)


@router.delete("/workspaces/{workspace_id}/github/installations/{inst_id}")
def unlink_installation(workspace_id: int, inst_id: int, request: Request, user: User = Depends(require_user),
                        db: Session = Depends(get_db)):
    """Remove the link from this workspace. Uninstalling the App itself is done on GitHub (manage_url)."""
    inst = _installation(db, user, workspace_id, inst_id, "admin")
    payload = installation_payload(inst)
    db.delete(inst)
    audit(db, request, "github_app.unlinked", user=user, workspace_id=workspace_id, target_type="github_installation",
          target_id=payload["github_installation_id"], details={"account": payload["account"]})
    db.commit()
    return {"unlinked": inst_id, "uninstall_on_github": payload["manage_url"]}


@router.post("/github/webhook", status_code=202)
async def webhook(request: Request, db: Session = Depends(get_db)):
    """GitHub App webhook. Only deliveries signed with GITHUB_APP_WEBHOOK_SECRET are processed."""
    if not cfg.CONFIG.github_app_webhook_secret:
        raise HTTPException(status_code=503, detail="webhook secret not configured")
    body = await request.body()
    if len(body) > 5 * 1024 * 1024 or not github_app.verify_webhook(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=401, detail="invalid signature")
    event = request.headers.get("x-github-event", "")
    payload = json.loads(body or b"{}")
    gid = (payload.get("installation") or {}).get("id")
    action = payload.get("action", "")
    if not gid:
        return {"ignored": event}
    rows = db.scalars(select(GithubInstallation).where(GithubInstallation.github_installation_id == int(gid))).all()
    for inst in rows:
        if event == "installation" and action == "deleted":
            inst.status, inst.token_encrypted, inst.token_expires_at = "removed", "", None
        elif event == "installation" and action == "suspend":
            inst.status, inst.token_encrypted, inst.token_expires_at = "suspended", "", None
        elif event == "installation" and action in ("unsuspend", "new_permissions_accepted", "created"):
            github_app.apply_details(inst, payload["installation"])
            inst.token_encrypted, inst.token_expires_at = "", None  # next token carries the new permissions
        elif event == "installation_repositories":
            inst.last_synced_at = utcnow()
        audit(db, None, f"github_webhook.{event}.{action}"[:64], workspace_id=inst.workspace_id,
              target_type="github_installation", target_id=gid, details={"status": inst.status})
    db.commit()
    return {"processed": event, "action": action, "installations": len(rows)}
