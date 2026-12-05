import os
import subprocess
import tomllib
from pathlib import Path

# Baseline Click checkout. Defaults to the clone managed by TaskForge
# (click-task-factory/.work/click); override with TASKFORGE_CLICK_REPO.
REPOSITORY_PATH = Path(
    os.environ.get(
        "TASKFORGE_CLICK_REPO",
        str(Path(__file__).resolve().parents[2] / ".work" / "click"),
    )
)


def git_command(*args):
    result = subprocess.run(
        ["git", *args],
        cwd=REPOSITORY_PATH,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def analyze_repository():
    if not REPOSITORY_PATH.is_dir():
        raise FileNotFoundError("Click repository not found")

    with (REPOSITORY_PATH / "pyproject.toml").open("rb") as file:
        project_data = tomllib.load(file)

    project = project_data.get("project", {})

    source_files = list(
        (REPOSITORY_PATH / "src").rglob("*.py")
    )
    test_files = list(
        (REPOSITORY_PATH / "tests").rglob("test_*.py")
    )

    test_functions = 0

    for test_file in test_files:
        content = test_file.read_text(
            encoding="utf-8",
            errors="replace",
        )
        test_functions += sum(
            line.lstrip().startswith("def test_")
            for line in content.splitlines()
        )

    return {
        "repository": project.get("name", "unknown"),
        "version": project.get("version", "unknown"),
        "path": str(REPOSITORY_PATH),
        "commit": git_command("rev-parse", "HEAD"),
        "tag": git_command("tag", "--points-at", "HEAD") or None,
        "git_status": (
            "clean"
            if not git_command("status", "--porcelain")
            else "modified"
        ),
        "source_files": len(source_files),
        "test_files": len(test_files),
        "test_functions": test_functions,
    }
