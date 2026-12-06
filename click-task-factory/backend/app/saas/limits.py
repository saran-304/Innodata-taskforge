"""Per-plan limits. Plans are planned tiers only; there is no billing."""

from __future__ import annotations

import os

from fastapi import HTTPException

PLANS = {
    "free": {"repositories": 5, "repo_imports_per_day": 20, "index_jobs_per_day": 50},
    "team": {"repositories": 50, "repo_imports_per_day": 200, "index_jobs_per_day": 500},
}


def limits_for(plan: str) -> dict:
    base = dict(PLANS.get(plan, PLANS["free"]))
    override = os.environ.get("TASKFORGE_MAX_REPOS_PER_WORKSPACE")
    if override and override.isdigit():
        base["repositories"] = int(override)
    return base


def enforce(current: int, plan: str, key: str) -> None:
    allowed = limits_for(plan)[key]
    if current >= allowed:
        raise HTTPException(status_code=429, detail=f"workspace limit reached: {key} = {allowed} on the '{plan}' plan")
