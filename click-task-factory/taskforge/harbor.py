"""Module G - Harbor validation engine.

Runs the real ``harbor`` CLI (v0.25.x) and reads its own output files; it
never writes a reward itself. Environment crashes are reported separately
from test failures.
"""

from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from taskforge.config import Settings

EXPECTED = {"nop": 0.0, "oracle": 1.0}


def harbor_version(settings: Settings) -> str | None:
    try:
        proc = subprocess.run([settings.harbor_bin, "--version"], capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return proc.stdout.strip() or None


def lint(package: Path, settings: Settings, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [settings.harbor_bin, "lint", str(package), "--json"], capture_output=True, text=True
    )
    (out_dir / "lint.json.txt").write_text(proc.stdout)
    (out_dir / "lint.stderr.txt").write_text(proc.stderr)
    try:
        findings = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        findings = [{"raw": proc.stdout}]
    human = subprocess.run([settings.harbor_bin, "lint", str(package)], capture_output=True, text=True)
    (out_dir / "lint.txt").write_text(human.stdout + human.stderr)
    return {
        "passed": proc.returncode == 0 and not findings,
        "exit_code": proc.returncode,
        "findings": findings,
        "evidence": str(out_dir / "lint.txt"),
    }


def run(package: Path, agent: str, out_dir: Path, settings: Settings) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [settings.harbor_bin, "run", "-p", str(package), "-a", agent, "-k", "1", "-o", str(out_dir), "--no-delete", "-y"]
    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    (out_dir / "harbor-cli.log").write_text(
        f"$ {' '.join(cmd)}\nexit={proc.returncode}\n\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
    summary = parse_job(out_dir, agent)
    summary.update(
        command=" ".join(cmd),
        cli_exit_code=proc.returncode,
        duration_sec=round(time.time() - started, 1),
        expected_reward=EXPECTED.get(agent),
    )
    summary["matches_expectation"] = (
        summary["outcome"] == "completed" and summary["reward"] == EXPECTED.get(agent)
    )
    return summary


def parse_job(out_dir: Path, agent: str) -> dict:
    """Read Harbor's job and trial result files from the newest job in ``out_dir``."""
    jobs = sorted(p for p in out_dir.iterdir() if p.is_dir() and (p / "result.json").exists())
    if not jobs:
        return {"agent": agent, "outcome": "no_result", "reward": None, "job_dir": None,
                "exceptions": {}, "grading": None}
    return parse_job_dir(jobs[-1], agent)


def parse_job_dir(job: Path, agent: str) -> dict:
    """Read one Harbor job folder (the folder holding the job-level result.json)."""
    job_result = json.loads((job / "result.json").read_text())
    trials = [p for p in job.iterdir() if p.is_dir() and (p / "result.json").exists()]
    trial = trials[0] if trials else None
    stats = job_result.get("stats", {})
    evals = next(iter(stats.get("evals", {}).values()), {})
    exceptions = evals.get("exception_stats", {})

    reward = None
    grading = None
    test_output = None
    exception_info = None
    if trial:
        reward_file = trial / "verifier" / "reward.txt"
        if reward_file.exists():
            reward = float(reward_file.read_text().strip())
        grading_file = trial / "verifier" / "grading.json"
        if grading_file.exists():
            grading = json.loads(grading_file.read_text())
        stdout_file = trial / "verifier" / "test-stdout.txt"
        if stdout_file.exists():
            test_output = str(stdout_file)
        trial_result = json.loads((trial / "result.json").read_text())
        exception_info = trial_result.get("exception_info")

    env_note = None
    if test_output:
        text = Path(test_output).read_text(errors="replace")
        if "No module named 'click'" in text and "click." not in text.split("No module named 'click'")[0][-40:]:
            env_note = "verifier could not import the click package (environment, not a test result)"
    if exceptions or exception_info or env_note:
        outcome = "environment_error"
    elif reward is None:
        outcome = "no_reward"
    else:
        outcome = "completed"
    return {
        "agent": agent,
        "outcome": outcome,
        "reward": reward,
        "job_mean_reward": (evals.get("metrics") or [{}])[0].get("mean"),
        "exceptions": exceptions,
        "exception_info": exception_info,
        "environment_note": env_note,
        "grading": grading,
        "job_dir": str(job),
        "trial_dir": str(trial) if trial else None,
        "test_output": test_output,
        "parsed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
