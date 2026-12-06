"""Relational schema for the SaaS layer.

Every repository-scoped row carries ``workspace_id``; all reads go through
workspace membership checks in ``app.saas.deps``. Schema changes are made with
Alembic migrations (``backend/app/saas/migrations``), never ``create_all`` in
production.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.saas.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# ------------------------------------------------------------------ accounts


class User(Timestamped, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    user_agent: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    user: Mapped[User] = relationship()


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Workspace(Timestamped, Base):
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    plan: Mapped[str] = mapped_column(String(32), default="free", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    members: Mapped[list["WorkspaceMember"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")


ROLES = ("owner", "admin", "member")
ROLE_RANK = {"member": 1, "admin": 2, "owner": 3}


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_member"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_ws_time", "workspace_id", "created_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class UsageRecord(Base):
    __tablename__ = "usage_records"
    __table_args__ = (Index("ix_usage_ws_kind", "workspace_id", "kind"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------------------ integrations


class GithubConnection(Timestamped, Base):
    __tablename__ = "github_connections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    github_user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    login: Mapped[str] = mapped_column(String(100), nullable=False)
    scopes: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)


class OAuthState(Base):
    __tablename__ = "oauth_states"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AIProviderConnection(Timestamped, Base):
    __tablename__ = "ai_provider_connections"
    __table_args__ = (UniqueConstraint("workspace_id", "provider", name="uq_ws_provider"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(String(300), default="", nullable=False)


# ------------------------------------------------------------------ repositories


class ConnectedRepository(Timestamped, Base):
    __tablename__ = "connected_repositories"
    __table_args__ = (UniqueConstraint("workspace_id", "full_name", name="uq_ws_repo"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(16), default="github", nullable=False)
    owner: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    full_name: Mapped[str] = mapped_column(String(201), nullable=False)
    clone_url: Mapped[str] = mapped_column(String(300), nullable=False)
    visibility: Mapped[str] = mapped_column(String(16), default="public", nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="url", nullable=False)  # url | github | builtin
    default_branch: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    size_kb: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    added_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # set when the repository was imported through a GitHub App installation (0002)
    installation_id: Mapped[int | None] = mapped_column(ForeignKey("github_installations.id", ondelete="SET NULL"))


class RepositoryCommit(Base):
    __tablename__ = "repository_commits"
    __table_args__ = (UniqueConstraint("repository_id", "sha", name="uq_repo_commit"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sha: Mapped[str] = mapped_column(String(40), nullable=False)
    branch: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    author: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class RepositoryIndex(Base):
    __tablename__ = "repository_indexes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    commit_id: Mapped[int] = mapped_column(
        ForeignKey("repository_commits.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    files_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    files_analyzed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    blobs_reused: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RepositoryFile(Base):
    __tablename__ = "repository_files_metadata"
    __table_args__ = (UniqueConstraint("index_id", "path", name="uq_index_path"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    index_id: Mapped[int] = mapped_column(
        ForeignKey("repository_indexes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(String(1000), nullable=False)
    blob_sha: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    language: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="other", nullable=False)


class BlobAnalysis(Base):
    """Per-content analysis, keyed by git blob SHA, so unchanged files are never re-analysed."""

    __tablename__ = "blob_analyses"
    blob_sha: Mapped[str] = mapped_column(String(40), primary_key=True)
    analyzer_version: Mapped[str] = mapped_column(String(16), primary_key=True)
    language: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    lines: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ------------------------------------------------------------------ jobs


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_status_created", "status", "created_at"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    log: Mapped[str] = mapped_column(Text, default="", nullable=False)
    result: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    locked_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ tasks and validation


class CodingTask(Timestamped, Base):
    __tablename__ = "coding_tasks"
    __table_args__ = (UniqueConstraint("repository_id", "slug", name="uq_repo_task"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="feature", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="proposed", nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    starting_commit: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    quality_score: Mapped[float | None] = mapped_column(Float)
    quality_accepted: Mapped[bool | None] = mapped_column(Boolean)
    package_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    spec: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class ValidationRun(Base):
    __tablename__ = "validation_runs"
    __table_args__ = (UniqueConstraint("repository_id", "run_key", name="uq_repo_run"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_key: Mapped[str] = mapped_column(String(64), nullable=False)
    engine: Mapped[str] = mapped_column(String(32), default="harbor", nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    generated_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    evidence_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    all_valid: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (UniqueConstraint("run_id", "task_id", name="uq_run_task"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("validation_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("coding_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    lint_passed: Mapped[bool | None] = mapped_column(Boolean)
    nop_reward: Mapped[float | None] = mapped_column(Float)
    oracle_reward: Mapped[float | None] = mapped_column(Float)
    valid: Mapped[bool | None] = mapped_column(Boolean)
    regression_no_new_failures: Mapped[bool | None] = mapped_column(Boolean)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


# ------------------------------------------------------------------ 0002: GitHub App, development tasks, approvals


class GithubInstallation(Timestamped, Base):
    """A GitHub App installation linked to a workspace by a user who can access it on GitHub."""

    __tablename__ = "github_installations"
    __table_args__ = (UniqueConstraint("workspace_id", "github_installation_id", name="uq_ws_installation"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    github_installation_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    account_login: Mapped[str] = mapped_column(String(100), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), default="User", nullable=False)
    repository_selection: Mapped[str] = mapped_column(String(16), default="selected", nullable=False)
    permissions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)  # active | suspended | removed
    linked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


DEV_STATUSES = ("backlog", "planned", "ready", "in_progress", "ai_running", "needs_approval", "testing", "review",
                "completed", "failed", "cancelled")
DEV_PRIORITIES = ("low", "medium", "high", "urgent")


class DevTask(Timestamped, Base):
    """A development task in the Developer Workspace (distinct from factory benchmark tasks)."""

    __tablename__ = "dev_tasks"
    __table_args__ = (UniqueConstraint("workspace_id", "number", name="uq_ws_dev_task_number"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    starting_commit: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="backlog", nullable=False, index=True)
    priority: Mapped[str] = mapped_column(String(8), default="medium", nullable=False)
    labels: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    related_files: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    assignee_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    assignee_agent: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    test_status: Mapped[str] = mapped_column(String(16), default="not_run", nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class DevTaskEvent(Base):
    __tablename__ = "dev_task_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("dev_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


APPROVAL_ACTIONS = {"create_branch": 3, "push": 3, "open_pr": 4, "update_pr": 4, "merge": 5}


class Approval(Base):
    """A user's approval for one remote write action, bound to a repository, branch and change hash."""

    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    dev_task_id: Mapped[int | None] = mapped_column(ForeignKey("dev_tasks.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    target_branch: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(8), default="once", nullable=False)  # once | task
    status: Mapped[str] = mapped_column(String(12), default="granted", nullable=False)  # granted | used | revoked
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ------------------------------------------------------------------ AI Software Engineer

AGENT_STAGES = ("new", "analysed", "discovered", "planned", "plan_approved", "implemented", "change_approved",
                "change_rejected", "committed", "pushed", "pr_opened", "closed")


class AgentSession(Timestamped, Base):
    """One AI Engineer session on one repository at a pinned commit; holds each stage's validated result."""

    __tablename__ = "agent_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_id: Mapped[int] = mapped_column(
        ForeignKey("connected_repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # "engineer": AI Engineer development session; "factory": task-generation session (0004)
    purpose: Mapped[str] = mapped_column(String(16), default="engineer", server_default="engineer", nullable=False,
                                         index=True)
    base_commit: Mapped[str] = mapped_column(String(40), nullable=False)
    stage: Mapped[str] = mapped_column(String(20), default="new", nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="gemini", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    suggestions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    selected: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    plan: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    dev_task_id: Mapped[int | None] = mapped_column(ForeignKey("dev_tasks.id", ondelete="SET NULL"))
    branch: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    work_dir: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    change: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # diff stat, head commit, summary
    tests: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # the server's own test run
    review: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # advisory AI review
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class AgentStep(Base):
    """Activity history: messages, tool calls and results, test runs, approvals, errors."""

    __tablename__ = "agent_steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # message | tool_call | test | approval | error | stage
    role: Mapped[str] = mapped_column(String(12), default="system", nullable=False)  # user | assistant | tool | system
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
