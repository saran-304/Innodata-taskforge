"""SaaS configuration, read from the environment (``.env`` is loaded by app.main)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parents[3]


def _bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class SaasConfig:
    environment: str
    data_dir: Path
    database_url: str
    secret_key: str | None
    cookie_secure: bool
    allow_signup: bool
    public_base_url: str
    github_client_id: str | None
    github_client_secret: str | None
    github_api: str
    github_web: str
    smtp_host: str | None
    max_repo_mb: int
    clone_timeout_s: int
    max_index_file_kb: int
    run_worker_in_process: bool

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

    @property
    def github_oauth_configured(self) -> bool:
        return bool(self.github_client_id and self.github_client_secret)

    @classmethod
    def from_env(cls) -> "SaasConfig":
        env = os.environ.get("TASKFORGE_ENV", "development").strip().lower()
        data_dir = Path(os.environ.get("TASKFORGE_DATA_DIR") or FACTORY_ROOT / "data")
        db_url = os.environ.get("DATABASE_URL") or f"sqlite:///{(data_dir / 'taskforge.db').as_posix()}"
        return cls(
            environment=env,
            data_dir=data_dir,
            database_url=db_url,
            secret_key=(os.environ.get("TASKFORGE_SECRET_KEY") or "").strip() or None,
            cookie_secure=_bool("TASKFORGE_COOKIE_SECURE", env == "production"),
            allow_signup=_bool("TASKFORGE_ALLOW_SIGNUP", True),
            public_base_url=(os.environ.get("TASKFORGE_PUBLIC_URL") or "http://127.0.0.1:8000").rstrip("/"),
            github_client_id=(os.environ.get("GITHUB_CLIENT_ID") or "").strip() or None,
            github_client_secret=(os.environ.get("GITHUB_CLIENT_SECRET") or "").strip() or None,
            github_api=(os.environ.get("TASKFORGE_GITHUB_API") or "https://api.github.com").rstrip("/"),
            github_web=(os.environ.get("TASKFORGE_GITHUB_WEB") or "https://github.com").rstrip("/"),
            smtp_host=(os.environ.get("TASKFORGE_SMTP_HOST") or "").strip() or None,
            max_repo_mb=_int("TASKFORGE_MAX_REPO_MB", 500),
            clone_timeout_s=_int("TASKFORGE_CLONE_TIMEOUT", 600),
            max_index_file_kb=_int("TASKFORGE_MAX_INDEX_FILE_KB", 512),
            run_worker_in_process=_bool("TASKFORGE_INPROCESS_WORKER", True),
        )


CONFIG = SaasConfig.from_env()


def reload_config() -> SaasConfig:
    """Re-read the environment (used by tests)."""
    global CONFIG
    CONFIG = SaasConfig.from_env()
    return CONFIG
