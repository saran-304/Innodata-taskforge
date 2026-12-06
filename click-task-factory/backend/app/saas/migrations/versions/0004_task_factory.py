"""Task factory: mark agent sessions as AI Engineer or task-generation sessions (additive: one column)

Revision ID: 0004_task_factory
Revises: 0003_ai_engineer
Create Date: 2026-12-06 15:00:00
"""
import sqlalchemy as sa
from alembic import op

revision = "0004_task_factory"
down_revision = "0003_ai_engineer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # existing rows are AI Engineer sessions; the server default fills them without rewriting other data
    # plain ALTER TABLE ADD COLUMN on SQLite and PostgreSQL (no table rebuild)
    op.add_column("agent_sessions", sa.Column("purpose", sa.String(length=16), nullable=False, server_default="engineer"))
    op.create_index("ix_agent_sessions_purpose", "agent_sessions", ["purpose"])


def downgrade() -> None:
    op.drop_index("ix_agent_sessions_purpose", table_name="agent_sessions")
    with op.batch_alter_table("agent_sessions") as batch:
        batch.drop_column("purpose")
