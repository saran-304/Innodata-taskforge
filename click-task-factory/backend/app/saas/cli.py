"""Operator commands. Run from click-task-factory/backend:

    python -m app.saas.cli migrate
    python -m app.saas.cli create-admin you@example.com
    python -m app.saas.cli import-factory you@example.com     # Click factory -> that user's first workspace
    python -m app.saas.cli reset-link someone@example.com     # prints a one-time reset link (no SMTP needed)
    python -m app.saas.cli worker                              # standalone job worker
"""

from __future__ import annotations

import argparse
import getpass
import logging
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # click-task-factory (taskforge package)

from taskforge.config import Settings, load_env_file  # noqa: E402

load_env_file()

from sqlalchemy import func, select  # noqa: E402

from app.saas import config as cfg  # noqa: E402
from app.saas import security  # noqa: E402
from app.saas.db import session_scope  # noqa: E402
from app.saas.models import User, Workspace, WorkspaceMember  # noqa: E402


def _user(db, email: str) -> User:
    user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None:
        sys.exit(f"no account with e-mail {email}")
    return user


def cmd_migrate(_args) -> None:
    from app.saas.migrate import upgrade

    upgrade()
    print(f"database is at the latest migration ({cfg.CONFIG.database_url.split('://', 1)[0]})")


def cmd_create_admin(args) -> None:
    from app.saas.routes_auth import create_workspace

    password = getpass.getpass("password for the admin account: ")
    problems = security.password_problems(password)
    if problems:
        sys.exit("password needs " + ", ".join(problems))
    with session_scope() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == args.email.lower()))
        if user is None:
            user = User(email=args.email.lower(), password_hash=security.hash_password(password),
                        display_name=args.email.split("@")[0])
            db.add(user)
            db.flush()
            create_workspace(db, user, "Admin workspace")
        else:
            user.password_hash = security.hash_password(password)
        user.is_platform_admin = True
    print(f"{args.email} is a platform admin")


def cmd_import_factory(args) -> None:
    from app.saas.factory_import import import_factory

    with session_scope() as db:
        user = _user(db, args.email)
        ws_id = args.workspace or db.scalar(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id, WorkspaceMember.role.in_(("owner", "admin")))
            .order_by(WorkspaceMember.workspace_id))
        if ws_id is None or db.get(Workspace, ws_id) is None:
            sys.exit("the user administers no workspace")
        result = import_factory(db, ws_id, Settings.from_env(), user.id)
    print(result)


def cmd_reset_link(args) -> None:
    from app.saas.routes_auth import issue_reset_token

    with session_scope() as db:
        token = issue_reset_token(db, _user(db, args.email))
    print(f"{cfg.CONFIG.public_base_url}/app#/reset?token={token}")
    print("valid for 30 minutes, single use; give it to the user over a trusted channel")


def cmd_worker(args) -> None:
    from app.saas import agent, factory_gen, jobs, repo_jobs  # noqa: F401  (handlers)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    jobs.recover_stale()
    worker = jobs.Worker(name="cli", poll_s=args.poll, report_sandbox_s=30)
    signal.signal(signal.SIGTERM, lambda *_: worker._stop.set())
    print(f"worker {worker.id} polling every {args.poll}s (Ctrl+C to stop)")
    try:
        worker.loop()
    except KeyboardInterrupt:
        pass
    finally:
        from app.saas import gemini

        gemini.close_all()  # each job closes its own client; this covers a job interrupted by Ctrl+C


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m app.saas.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate").set_defaults(fn=cmd_migrate)
    a = sub.add_parser("create-admin")
    a.add_argument("email")
    a.set_defaults(fn=cmd_create_admin)
    i = sub.add_parser("import-factory")
    i.add_argument("email")
    i.add_argument("--workspace", type=int)
    i.set_defaults(fn=cmd_import_factory)
    r = sub.add_parser("reset-link")
    r.add_argument("email")
    r.set_defaults(fn=cmd_reset_link)
    w = sub.add_parser("worker")
    w.add_argument("--poll", type=float, default=1.0)
    w.set_defaults(fn=cmd_worker)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
