"""Module H - Results and analytics.

Aggregates the JSON written by the pipeline (and the legacy Harbor evidence
from 2026-12-03) into one structure for the dashboard and CLI. Nothing here
is hard-coded: a value that has not been produced yet is reported as None.
"""

from __future__ import annotations

import json
from pathlib import Path

from taskforge import harbor
from taskforge.config import Settings


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _legacy_task(settings: Settings, group: str) -> str | None:
    """Map a legacy evidence folder (e.g. ``async-oracle``) to its task slug."""
    key = group.split("-")[0]
    for spec in sorted(settings.task_sources.glob("*/spec.json")):
        slug = spec.parent.name
        if key in slug.split("-"):
            return slug
    return None


def legacy_history(settings: Settings) -> list[dict]:
    """Parse pre-existing Harbor job folders (kept untouched as evidence)."""
    rows = []
    roots = [settings.factory_root / "validation", settings.factory_root / "evidence"]
    for root in roots:
        if not root.exists():
            continue
        for group in sorted(root.iterdir()):
            if not group.is_dir() or group.name == "runs":
                continue
            jobs = [p for p in group.iterdir() if p.is_dir() and (p / "result.json").exists()]
            for job in sorted(jobs):
                parsed = harbor.parse_job_dir(job, "oracle" if "oracle" in group.name else "nop")
                task = _legacy_task(settings, group.name)
                rows.append(
                    {
                        "source": "legacy",
                        "label": f"{group.name}/{job.name}",
                        "task": task,
                        "agent": parsed["agent"],
                        "reward": parsed["reward"],
                        "outcome": parsed["outcome"],
                        "exceptions": parsed["exceptions"],
                        "path": str(job.relative_to(settings.factory_root)),
                    }
                )
    return rows


def history(settings: Settings) -> list[dict]:
    rows = legacy_history(settings)
    hist = settings.output_dir / "validation_history.jsonl"
    if hist.exists():
        for line in hist.read_text().splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            for task, r in entry["tasks"].items():
                for agent in ("nop", "oracle"):
                    rows.append(
                        {
                            "source": "taskforge",
                            "label": entry["run_id"],
                            "task": task,
                            "agent": agent,
                            "reward": r[agent],
                            "outcome": r[f"{agent}_outcome"],
                            "lint": r["lint"],
                            "at": entry["at"],
                            "path": f"validation/runs/{entry['run_id']}/{task}/{agent}",
                        }
                    )
    return rows


def task_details(settings: Settings, slug: str) -> dict:
    out = settings.output_dir
    package = settings.packages_dir / slug
    spec = _read(settings.task_sources / slug / "spec.json")
    validation = _read(out / "validation_report.json") or {}
    v = validation.get("tasks", {}).get(slug)
    cls = _read(out / "classification" / f"{slug}.json") or {}
    quality = _read(out / "quality" / f"{slug}.json")
    reference = _read(out / "reference" / f"{slug}.json")
    instruction = (package / "instruction.md").read_text() if (package / "instruction.md").exists() else None
    f2p = _read(package / "tests" / "fail_to_pass.json") or {"tests": []}
    p2p = _read(package / "tests" / "pass_to_pass.json") or {"tests": []}
    return {
        "slug": slug,
        "spec": spec,
        "instruction": instruction,
        "package": str(package.relative_to(settings.factory_root)) if package.exists() else None,
        "fail_to_pass": f2p["tests"],
        "pass_to_pass_count": len(p2p["tests"]),
        "classification": cls,
        "quality": quality,
        "reference": reference,
        "validation": v,
        "patch": (package / "solution" / "solution.patch").read_text() if (package / "solution" / "solution.patch").exists() else None,
        "tests_source": (package / "tests" / "test_outputs.py").read_text() if (package / "tests" / "test_outputs.py").exists() else None,
    }


def overview(settings: Settings) -> dict:
    out = settings.output_dir
    analysis = _read(out / "repository_analysis.json")
    disc = _read(out / "feature_discovery.json")
    div = _read(out / "task_diversity_report.json")
    validation = _read(out / "validation_report.json")
    run = _read(out / "pipeline_run.json")

    slugs = sorted(p.parent.name for p in settings.task_sources.glob("*/spec.json"))
    tasks = []
    for slug in slugs:
        q = _read(out / "quality" / f"{slug}.json")
        cls = _read(out / "classification" / f"{slug}.json") or {}
        v = (validation or {}).get("tasks", {}).get(slug)
        spec = _read(settings.task_sources / slug / "spec.json") or {}
        tasks.append(
            {
                "slug": slug,
                "title": spec.get("title"),
                "category": spec.get("category"),
                "built": (settings.packages_dir / slug / "task.toml").exists(),
                "quality_score": q["score"] if q else None,
                "quality_accepted": q["accepted"] if q else None,
                "blocking_failures": q["blocking_failures"] if q else None,
                "selected": slug in (div or {}).get("selected", []),
                "fail_to_pass": len(cls.get("fail_to_pass", [])) if cls else None,
                "pass_to_pass": cls.get("pass_to_pass") if cls else None,
                "baseline_regression": (cls.get("baseline_counts") or {}).get("regression"),
                "lint": v["lint"]["passed"] if v else None,
                "nop": v["nop"]["reward"] if v else None,
                "nop_outcome": v["nop"]["outcome"] if v else None,
                "oracle": v["oracle"]["reward"] if v else None,
                "oracle_outcome": v["oracle"]["outcome"] if v else None,
                "valid": v["valid"] if v else None,
                "validation_run": (v.get("run_id") or validation.get("run_id")) if v else None,
                "evidence": f"validation/runs/{v.get('run_id') or validation['run_id']}/{slug}" if v else None,
                "regression_no_new_failures": (v.get("regression") or {}).get("no_new_failures") if v else None,
            }
        )

    status_counts = (disc or {}).get("status_counts", {})
    return {
        "repository": (analysis or {}).get("repository"),
        "baseline": (analysis or {}).get("baseline"),
        "analysis_summary": {
            "modules": analysis["source"]["module_count"],
            "public_functions": analysis["source"]["public_functions"],
            "public_classes": analysis["source"]["public_classes"],
            "test_files": analysis["tests"]["test_files"],
            "test_functions": analysis["tests"]["test_functions"],
        }
        if analysis
        else None,
        "discovery": {
            "candidates": (disc or {}).get("candidate_count"),
            "status_counts": status_counts,
            "sources": (disc or {}).get("sources"),
            "mode": (disc or {}).get("mode"),
            "live_llm_used": (disc or {}).get("live_llm_used"),
        },
        "generated_tasks": sum(1 for t in tasks if t["built"]),
        "quality_accepted": sum(1 for t in tasks if t["quality_accepted"]),
        "quality_rejected": sum(1 for t in tasks if t["quality_accepted"] is False),
        "selected": (div or {}).get("selected", []),
        "validation": {
            "run_id": (validation or {}).get("run_id"),
            "harbor_version": (validation or {}).get("harbor_version"),
            "all_valid": (validation or {}).get("all_valid"),
            "runs": (validation or {}).get("runs") or ([validation["run_id"]] if validation else []),
            "valid_count": sum(1 for t in tasks if t["valid"]),
        },
        "tasks": tasks,
        "pipeline_run": run,
    }
