"""Programmatic Alembic entry points (no alembic.ini needed)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from app.saas import config as cfg

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def alembic_config(url: str | None = None) -> Config:
    conf = Config()
    conf.set_main_option("script_location", str(MIGRATIONS))
    conf.set_main_option("sqlalchemy.url", url or cfg.CONFIG.database_url)
    return conf


def upgrade(url: str | None = None, revision: str = "head") -> None:
    if (url or cfg.CONFIG.database_url).startswith("sqlite"):
        db_path = (url or cfg.CONFIG.database_url).split("///", 1)[-1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(url), revision)
    _check_foreign_keys(url or cfg.CONFIG.database_url)


def _check_foreign_keys(url: str) -> None:
    """After a SQLite migration, fail loudly if any row lost its parent."""
    if not url.startswith("sqlite"):
        return
    from sqlalchemy import create_engine

    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            bad = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    finally:
        eng.dispose()
    if bad:
        raise RuntimeError(f"foreign key check failed after migration: {bad[:5]}")


def current(url: str | None = None) -> None:
    command.current(alembic_config(url), verbose=False)
