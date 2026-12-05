"""Central configuration. Every value can be overridden with an environment variable."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parents[1]

BASELINE_REPO_URL = "https://github.com/pallets/click"
BASELINE_COMMIT = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"

# Pinned base image (python:3.12-slim, linux/amd64 + multi-arch index digest).
BASE_IMAGE = (
    "python:3.12-slim@sha256:"
    "5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
)

# Test-runner dependencies vendored into every task image as wheels.
PINNED_TEST_REQUIREMENTS = ["pytest==8.4.1", "pytest-json-ctrf==0.3.5"]
PINNED_BUILD_REQUIREMENTS = ["flit_core==3.12.0"]

TASKS_PER_REPOSITORY = 5


@dataclass
class Settings:
    factory_root: Path = FACTORY_ROOT
    baseline_commit: str = BASELINE_COMMIT
    repo_url: str = BASELINE_REPO_URL
    base_image: str = BASE_IMAGE
    work_dir: Path = field(default_factory=lambda: FACTORY_ROOT / ".work")
    task_sources: Path = field(default_factory=lambda: FACTORY_ROOT / "task_sources")
    packages_dir: Path = field(default_factory=lambda: FACTORY_ROOT / "harbor-tasks")
    output_dir: Path = field(default_factory=lambda: FACTORY_ROOT / "output")
    validation_dir: Path = field(default_factory=lambda: FACTORY_ROOT / "validation" / "runs")
    wheels_dir: Path = field(default_factory=lambda: FACTORY_ROOT / "vendor" / "wheels")
    discovery_batches: list[Path] = field(
        default_factory=lambda: [
            FACTORY_ROOT / "generated-tasks" / "discovery-batch.json",
            FACTORY_ROOT / "generated-tasks" / "discovery-batch-v2.json",
        ]
    )
    harbor_bin: str = "harbor"
    docker_bin: str = "docker"

    @property
    def baseline_repo(self) -> Path:
        override = os.environ.get("TASKFORGE_CLICK_REPO")
        return Path(override) if override else self.work_dir / "click"

    @classmethod
    def from_env(cls) -> "Settings":
        s = cls()
        if os.environ.get("TASKFORGE_HARBOR"):
            s.harbor_bin = os.environ["TASKFORGE_HARBOR"]
        if os.environ.get("TASKFORGE_OUTPUT"):
            s.output_dir = Path(os.environ["TASKFORGE_OUTPUT"])
        return s


def load_env_file(path: Path | None = None) -> list[str]:
    """Load KEY=VALUE lines from the repository's .env without overriding
    variables that are already set. Returns the names loaded (never values)."""
    path = path or FACTORY_ROOT.parent / ".env"
    loaded: list[str] = []
    if not path.is_file():
        return loaded
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ and value:
            os.environ[key] = value
            loaded.append(key)
    return loaded
