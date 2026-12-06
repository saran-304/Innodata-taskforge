"""/api/v1/auth: sign-up, sign-in, sessions, password reset, profile."""

from __future__ import annotations

import logging
import re
import smtplib
from datetime import timedelta, timezone
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.saas import config as cfg
from app.saas import demo, ratelimit, security
from app.saas.db import get_db
from app.saas.deps import audit, end_session, optional_user, require_user, start_session
from app.saas.models import (
    AuthSession,
    GithubConnection,
    PasswordResetToken,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
LOGGER = logging.getLogger("taskforge.auth")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$")
RESET_TTL = timedelta(minutes=30)


def _email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL_RE.match(value):
        raise ValueError("enter a valid e-mail address")
    return value


class SignupIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)
    display_name: str = Field(default="", max_length=120)
    workspace_name: str = Field(default="", max_length=120)

    _v = field_validator("email")(_email)


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)

    _v = field_validator("email")(_email)


class ForgotIn(BaseModel):
    email: str = Field(max_length=320)

    _v = field_validator("email")(_email)


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(max_length=200)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


class ProfileIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"
    return s


def unique_workspace_slug(db: Session, name: str) -> str:
    base = slugify(name)
    slug, n = base, 1
    while db.scalar(select(Workspace.id).where(Workspace.slug == slug)) is not None:
        n += 1
        slug = f"{base}-{n}"
    return slug


def create_workspace(db: Session, owner: User, name: str) -> Workspace:
    ws = Workspace(name=name.strip() or "My workspace", slug=unique_workspace_slug(db, name), created_by=owner.id)
    db.add(ws)
    db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=owner.id, role="owner"))
    return ws


def user_payload(db: Session, user: User) -> dict:
    rows = db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.id)
    ).all()
    gh = db.scalar(select(GithubConnection).where(GithubConnection.user_id == user.id))
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "is_platform_admin": user.is_platform_admin,
        "workspaces": [{"id": w.id, "name": w.name, "slug": w.slug, "role": role, "plan": w.plan} for w, role in rows],
        "github": {"connected": bool(gh), "login": gh.login if gh else None, "scopes": gh.scopes if gh else None},
    }


@router.get("/config")
def auth_config(request: Request):
    """What the sign-in page needs to know; no secrets."""
    c = cfg.CONFIG
    return {
        "signup_enabled": c.allow_signup,
        "password_reset_email": bool(c.smtp_host),
        "github_oauth_configured": c.github_oauth_configured,
        "demo_mode": demo.trusted(request)[0],
    }


@router.post("/demo", dependencies=[Depends(ratelimit.limit("demo", 30, 300))])
def demo_login(request: Request, response: Response, db: Session = Depends(get_db)):
    """Local-only demo sign-in (see app/saas/demo.py). Every other route keeps its normal checks."""
    if request.headers.get("x-devfactory-demo") != "1":
        raise HTTPException(status_code=400, detail="missing X-DevFactory-Demo header")
    ok, why = demo.trusted(request)
    if not ok:
        raise HTTPException(status_code=403, detail=why)
    user = db.scalar(select(User).where(func.lower(User.email) == demo.DEMO_EMAIL))
    if user is None:
        # the password is a random secret nobody knows: the demo account cannot sign in with a password
        user = User(email=demo.DEMO_EMAIL, password_hash=security.hash_password(security.new_token()),
                    display_name=demo.DEMO_NAME)
        db.add(user)
        db.flush()
        create_workspace(db, user, demo.DEMO_WORKSPACE)
    if not user.is_active:
        raise HTTPException(status_code=403, detail="the demo account is disabled")
    start_session(db, user, request, response)
    audit(db, request, "user.demo_login", user=user, target_type="user", target_id=user.id)
    db.commit()
    return user_payload(db, user)


@router.post("/signup", dependencies=[Depends(ratelimit.limit("signup", 5, 600))])
def signup(body: SignupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not cfg.CONFIG.allow_signup:
        raise HTTPException(status_code=403, detail="sign-up is disabled on this server")
    problems = security.password_problems(body.password)
    if problems:
        raise HTTPException(status_code=422, detail="password needs " + ", ".join(problems))
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email)) is not None:
        raise HTTPException(status_code=409, detail="an account with this e-mail already exists")
    user = User(
        email=body.email,
        password_hash=security.hash_password(body.password),
        display_name=body.display_name.strip() or body.email.split("@")[0],
    )
    db.add(user)
    db.flush()
    ws = create_workspace(db, user, body.workspace_name or f"{user.display_name}'s workspace")
    audit(db, request, "user.signup", user=user, workspace_id=ws.id, target_type="user", target_id=user.id)
    start_session(db, user, request, response)
    db.commit()
    return user_payload(db, user)


@router.post("/login", dependencies=[Depends(ratelimit.limit("login", 10, 300))])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ratelimit.check(f"login-email:{body.email}", 10, 900)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email))
    ok = security.verify_password(body.password, user.password_hash if user else security.DUMMY_HASH)
    if not user or not ok or not user.is_active:
        if user:
            audit(db, request, "user.login_failed", user=user, target_type="user", target_id=user.id)
            db.commit()
        raise HTTPException(status_code=401, detail="invalid e-mail or password")
    start_session(db, user, request, response)
    audit(db, request, "user.login", user=user, target_type="user", target_id=user.id)
    db.commit()
    return user_payload(db, user)


@router.post("/logout")
def logout(request: Request, response: Response, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    end_session(db, request, response)
    if user:
        audit(db, request, "user.logout", user=user, target_type="user", target_id=user.id)
    db.commit()
    return {"signed_out": True}


@router.get("/session")
def session_state(user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    """Signed-in state without a 401, so a signed-out page load logs no error."""
    return {"signed_in": user is not None, "user": user_payload(db, user) if user else None}


@router.get("/me")
def me(user: User = Depends(require_user), db: Session = Depends(get_db)):
    return user_payload(db, user)


@router.patch("/me")
def update_me(body: ProfileIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    user.display_name = body.display_name.strip()
    audit(db, request, "user.profile_updated", user=user, target_type="user", target_id=user.id)
    db.commit()
    return user_payload(db, user)


@router.get("/sessions")
def my_sessions(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    from app.saas.deps import SESSION_COOKIE

    current = security.token_hash(request.cookies.get(SESSION_COOKIE, ""))
    rows = db.scalars(select(AuthSession).where(AuthSession.user_id == user.id).order_by(AuthSession.created_at.desc()))
    return [
        {
            "id": s.id,
            "created_at": s.created_at.isoformat(),
            "last_seen_at": s.last_seen_at.isoformat(),
            "user_agent": s.user_agent,
            "ip": s.ip,
            "current": s.token_hash == current,
        }
        for s in rows
    ]


@router.post("/sessions/revoke-others")
def revoke_others(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    from app.saas.deps import SESSION_COOKIE

    current = security.token_hash(request.cookies.get(SESSION_COOKIE, ""))
    n = db.execute(
        delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.token_hash != current)
    ).rowcount
    audit(db, request, "user.sessions_revoked", user=user, target_type="user", target_id=user.id, details={"count": n})
    db.commit()
    return {"revoked": n}


@router.post("/password/change", dependencies=[Depends(ratelimit.limit("pwchange", 10, 600))])
def change_password(body: ChangePasswordIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    if not security.verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=403, detail="current password is wrong")
    problems = security.password_problems(body.new_password)
    if problems:
        raise HTTPException(status_code=422, detail="password needs " + ", ".join(problems))
    user.password_hash = security.hash_password(body.new_password)
    audit(db, request, "user.password_changed", user=user, target_type="user", target_id=user.id)
    db.commit()
    return {"changed": True}


def issue_reset_token(db: Session, user: User) -> str:
    token = security.new_token()
    db.add(PasswordResetToken(user_id=user.id, token_hash=security.token_hash(token), expires_at=utcnow() + RESET_TTL))
    return token


def send_reset_email(to: str, link: str) -> None:
    """Deliver the reset link over SMTP (TASKFORGE_SMTP_* settings)."""
    import os

    msg = EmailMessage()
    msg["Subject"] = "DEVFACTORY password reset"
    msg["From"] = os.environ.get("TASKFORGE_SMTP_FROM", "no-reply@localhost")
    msg["To"] = to
    msg.set_content(f"Use this link within 30 minutes to choose a new password:\n\n{link}\n\nIgnore this e-mail if you did not ask for it.")
    host = cfg.CONFIG.smtp_host
    port = int(os.environ.get("TASKFORGE_SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=20) as smtp:
        if os.environ.get("TASKFORGE_SMTP_STARTTLS", "1") != "0":
            smtp.starttls()
        if os.environ.get("TASKFORGE_SMTP_USER"):
            smtp.login(os.environ["TASKFORGE_SMTP_USER"], os.environ.get("TASKFORGE_SMTP_PASSWORD", ""))
        smtp.send_message(msg)


@router.post("/password/forgot", status_code=202, dependencies=[Depends(ratelimit.limit("forgot", 5, 900))])
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    if not cfg.CONFIG.smtp_host:
        raise HTTPException(
            status_code=503,
            detail="password-reset e-mail is not configured on this server; an administrator can issue a reset "
            "link with `python -m app.saas.cli reset-link <email>`",
        )
    user = db.scalar(select(User).where(func.lower(User.email) == body.email))
    if user and user.is_active:
        token = issue_reset_token(db, user)
        db.commit()
        try:
            send_reset_email(user.email, f"{cfg.CONFIG.public_base_url}/app#/reset?token={token}")
        except (OSError, smtplib.SMTPException):
            LOGGER.exception("password reset e-mail could not be sent")
            raise HTTPException(status_code=502, detail="the reset e-mail could not be sent; try again later")
        audit(db, request, "user.password_reset_requested", user=user, target_type="user", target_id=user.id)
        db.commit()
    # Same answer whether or not the address exists.
    return {"accepted": True}


@router.post("/password/reset", dependencies=[Depends(ratelimit.limit("reset", 10, 900))])
def reset_password(body: ResetIn, request: Request, db: Session = Depends(get_db)):
    row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == security.token_hash(body.token)))
    expires = row.expires_at if row else None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if row is None or row.used_at is not None or expires < utcnow():
        raise HTTPException(status_code=400, detail="this reset link is invalid or has expired")
    problems = security.password_problems(body.new_password)
    if problems:
        raise HTTPException(status_code=422, detail="password needs " + ", ".join(problems))
    user = db.get(User, row.user_id)
    user.password_hash = security.hash_password(body.new_password)
    row.used_at = utcnow()
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))  # sign out everywhere
    audit(db, request, "user.password_reset", user=user, target_type="user", target_id=user.id)
    db.commit()
    return {"reset": True}
