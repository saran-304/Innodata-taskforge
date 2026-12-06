import os
import sys
import tempfile
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(FACTORY / "backend"))

# Job records written by API tests go to a throw-away file, never into the
# real output/jobs.json history.
os.environ.setdefault("TASKFORGE_JOBS_FILE", str(Path(tempfile.mkdtemp(prefix="tf-jobs-")) / "jobs.json"))

# SaaS layer: a throw-away data directory and database for every test run.
# A real DATABASE_URL from the shell or .env is never used by the tests; set
# TASKFORGE_TEST_DATABASE_URL to run the suite against a scratch PostgreSQL (its public schema is
# dropped and recreated at the start of each run: never point it at a database with real data).
_SAAS_DATA = Path(tempfile.mkdtemp(prefix="tf-saas-"))
os.environ["TASKFORGE_DATA_DIR"] = str(_SAAS_DATA)
os.environ["DATABASE_URL"] = os.environ.get("TASKFORGE_TEST_DATABASE_URL") or f"sqlite:///{(_SAAS_DATA / 'test.db').as_posix()}"
os.environ["TASKFORGE_INPROCESS_WORKER"] = "0"  # tests drain the job queue explicitly
os.environ["TASKFORGE_ALLOW_LOCAL_REPOS"] = "1"  # file:// fixtures; refused when TASKFORGE_ENV=production
os.environ["TASKFORGE_AUTO_MIGRATE"] = "0"
for _name in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "TASKFORGE_SMTP_HOST", "TASKFORGE_SECRET_KEY"):
    os.environ.pop(_name, None)

from app.saas import config as _saas_config  # noqa: E402

_saas_config.reload_config()

from app.saas.migrate import upgrade as _upgrade  # noqa: E402

if os.environ.get("TASKFORGE_TEST_DATABASE_URL"):
    # A scratch PostgreSQL database dedicated to tests: start every run from an empty schema, so data
    # left by an earlier run (e.g. content-addressed blob analyses) cannot change the results.
    from sqlalchemy import create_engine as _create_engine

    _eng = _create_engine(os.environ["TASKFORGE_TEST_DATABASE_URL"])
    with _eng.begin() as _conn:
        _conn.exec_driver_sql("DROP SCHEMA public CASCADE")
        _conn.exec_driver_sql("CREATE SCHEMA public")
    _eng.dispose()

_upgrade()

import uuid  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture
def account():
    """Factory: sign up a fresh user; returns a TestClient carrying its session
    and CSRF header, with .email/.password/.me attributes."""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.saas import ratelimit

    def make(password: str = "Correct-Horse-9", **extra):
        ratelimit.reset()
        client = TestClient(app)
        email = f"u{uuid.uuid4().hex[:12]}@example.test"
        r = client.post("/api/v1/auth/signup", json={"email": email, "password": password, **extra})
        assert r.status_code == 200, r.text
        client.headers["x-csrf-token"] = client.cookies.get("tf_csrf")
        client.email, client.password, client.me = email, password, r.json()
        client.ws = client.me["workspaces"][0]["id"]
        return client

    return make
