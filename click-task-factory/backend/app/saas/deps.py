"""Request dependencies: session user, CSRF, workspace authorisation, audit."""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas import config as cfg
from app.saas import security
from app.saas.db import get_db
from app.saas.models import ROLE_RANK, AuditLog, AuthSession, User, Workspace, WorkspaceMember, utcnow
from app.saas.ratelimit import client_ip

SESSION_COOKIE = "tf_session"
CSRF_COOKIE = "tf_csrf"
CSRF_HEADER = "x-csrf-token"
SESSION_TTL = timedelta(days=7)
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def start_session(db: Session, user: User, request: Request, response: Response) -> None:
    token, csrf = security.new_token(), security.new_token()
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=security.token_hash(token),
            csrf_hash=security.token_hash(csrf),
            expires_at=utcnow() + SESSION_TTL,
            user_agent=(request.headers.get("user-agent") or "")[:200],
            ip=client_ip(request),
        )
    )
    user.last_login_at = utcnow()
    secure = cfg.CONFIG.cookie_secure
    max_age = int(SESSION_TTL.total_seconds())
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True, secure=secure, samesite="lax", path="/")
    # Readable by the page's own JavaScript so it can echo it in X-CSRF-Token.
    response.set_cookie(CSRF_COOKIE, csrf, max_age=max_age, httponly=False, secure=secure, samesite="lax", path="/")


def end_session(db: Session, request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash(token)))
        if row:
            db.delete(row)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def session_for(db: Session, request: Request) -> AuthSession | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    row = db.scalar(select(AuthSession).where(AuthSession.token_hash == security.token_hash(token)))
    if row is None or _aware(row.expires_at) < utcnow() or not row.user.is_active:
        return None
    return row


def verify_csrf(request: Request, sess: AuthSession) -> None:
    if request.method not in UNSAFE:
        return
    header = request.headers.get(CSRF_HEADER, "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    if not header or not hmac.compare_digest(header, cookie):
        raise HTTPException(status_code=403, detail="missing or invalid CSRF token")
    if not hmac.compare_digest(security.token_hash(header), sess.csrf_hash):
        raise HTTPException(status_code=403, detail="CSRF token does not belong to this session")


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    sess = session_for(db, request)
    if sess is None:
        return None
    verify_csrf(request, sess)
    now = utcnow()
    if (now - _aware(sess.last_seen_at)).total_seconds() > 300:
        sess.last_seen_at = now
        db.commit()
    return sess.user


def require_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="sign in required")
    return user


def membership(db: Session, user: User, workspace_id: int) -> WorkspaceMember | None:
    return db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id
        )
    )


def require_role(db: Session, user: User, workspace_id: int, minimum: str = "member") -> WorkspaceMember:
    """Return the membership or raise 404 (not 403, so workspace ids do not leak)."""
    m = membership(db, user, workspace_id)
    if m is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    if ROLE_RANK[m.role] < ROLE_RANK[minimum]:
        raise HTTPException(status_code=403, detail=f"requires the {minimum} role in this workspace")
    return m


def workspace_or_404(db: Session, workspace_id: int) -> Workspace:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return ws


def audit(
    db: Session,
    request: Request | None,
    action: str,
    *,
    user: User | None = None,
    workspace_id: int | None = None,
    target_type: str = "",
    target_id: str | int = "",
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            workspace_id=workspace_id,
            user_id=user.id if user else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            details=details or {},
            ip=client_ip(request) if request else "",
        )
    )


def request_is_platform_admin(request: Request) -> bool:
    """Used by the legacy factory API's write gate: a signed-in platform admin
    may run factory stages (CSRF-checked like every other session write)."""
    from app.saas.db import new_session

    db = new_session()
    try:
        sess = session_for(db, request)
        if sess is None or not sess.user.is_platform_admin:
            return False
        verify_csrf(request, sess)
        return True
    finally:
        db.close()
