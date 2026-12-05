"""End-to-end pipeline orchestration. Every stage writes JSON under ``output/``."""

from __future__ import annotations

import json
import shutil
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from taskforge import analyzer, builder, discovery, diversity, harbor, quality, reference, regression, testgen
from taskforge.config import TASKS_PER_REPOSITORY, Settings
from taskforge.gitutil import ensure_baseline_clone

Log = Callable[[str], None]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return path


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def load_specs(settings: Settings) -> list[dict]:
    specs = []
    for path in sorted(settings.task_sources.glob("*/spec.json")):
        specs.append(json.loads(path.read_text(encoding="utf-8")))
    return specs


# ---------------------------------------------------------------- stages


def stage_analyze(settings: Settings, log: Log) -> dict:
    ensure_baseline_clone(settings.baseline_repo, settings.repo_url, settings.baseline_commit)
    report = analyzer.analyze(settings)
    _write(settings.output_dir / "repository_analysis.json", report)
    log(
        f"analysis: Click {report['repository']['version']} @ {report['baseline']['commit'][:12]} "
        f"({report['source']['module_count']} modules, {report['tests']['test_functions']} test functions)"
    )
    if not report["baseline"]["matches"]:
        raise RuntimeError("baseline commit verification failed")
    return report


def stage_discover(settings: Settings, log: Log, mode: str = "auto") -> dict:
    analysis = _read(settings.output_dir / "repository_analysis.json") or stage_analyze(settings, log)
    report = discovery.discover(settings, analysis, mode)
    _write(settings.output_dir / "feature_discovery.json", report)
    live = next((s for s in report["sources"] if s.get("kind") == "live_llm"), {})
    log(f"discovery (mode={mode}): live LLM {live.get('status')}{' - ' + live['error'] if live.get('error') else ''}")
    log(f"discovery: {report['candidate_count']} candidates {report['status_counts']}")
    return report


def stage_build(settings: Settings, log: Log, only: list[str] | None = None) -> dict:
    disc = _read(settings.output_dir / "feature_discovery.json") or stage_discover(settings, log)
    by_source = {c.get("task_source"): c for c in disc["candidates"] if c.get("task_source")}
    results = {}
    for spec in load_specs(settings):
        slug = spec["slug"]
        if only and slug not in only:
            continue
        source = settings.task_sources / slug
        entry = by_source.get(slug)
        log(f"[{slug}] reference checks")
        ref = reference.check_reference(source / "reference.patch", settings, slug)
        _write(settings.output_dir / "reference" / f"{slug}.json", ref)
        log(f"[{slug}] building Harbor package")
        package = builder.build_package(spec, source, settings)
        run_dir = settings.work_dir / "classification" / slug
        if run_dir.exists():
            shutil.rmtree(run_dir)
        log(f"[{slug}] classifying tests in Docker (baseline vs reference, --network none)")
        try:
            cls = testgen.classify(package, settings, run_dir)
        except Exception as exc:  # reported, never hidden
            cls = {"ok": False, "environment_errors": [f"{type(exc).__name__}: {exc}"]}
        if cls.get("ok"):
            builder.write_test_lists(package, spec, settings, cls["fail_to_pass"], cls["pass_to_pass"])
        summary = {k: (len(v) if k in ("pass_to_pass",) else v) for k, v in cls.items()}
        _write(settings.output_dir / "classification" / f"{slug}.json", summary)
        q = quality.evaluate(spec, package, entry, ref, cls, None, settings)
        _write(settings.output_dir / "quality" / f"{slug}.json", q)
        log(f"[{slug}] quality score {q['score']} accepted={q['accepted']} failures={q['blocking_failures']}")
        results[slug] = q
    return results


def stage_diversity(settings: Settings, log: Log) -> dict:
    specs = {s["slug"]: s for s in load_specs(settings)}
    qualities = {slug: _read(settings.output_dir / "quality" / f"{slug}.json") for slug in specs}
    features = [diversity.task_features(specs[s], settings.task_sources / s) for s in specs]
    pairs = diversity.pairwise(features)
    accepted = [s for s, q in qualities.items() if q and q["accepted"]]
    order = sorted(
        accepted,
        key=lambda s: (-qualities[s]["score"], -len(_read(settings.output_dir / "classification" / f"{s}.json").get("fail_to_pass", [])), s),
    )
    chosen, skipped = diversity.select(order, pairs, TASKS_PER_REPOSITORY)
    report = {
        "schema": "taskforge/task_diversity/v1",
        "generated_at": _now(),
        "method": {
            "dimensions": diversity.DIMENSIONS,
            "mean_threshold": diversity.MEAN_THRESHOLD,
            "dimension_threshold": diversity.DIM_THRESHOLD,
            "rule": "pair too similar if mean > mean_threshold or >= 2 dimensions > dimension_threshold",
        },
        "candidates": list(specs),
        "quality_accepted": accepted,
        "quality_rejected": {s: qualities[s]["blocking_failures"] for s in specs if s not in accepted and qualities[s]},
        "priority_order": order,
        "selected": chosen,
        "not_selected": skipped,
        "pairs": pairs,
        "selected_pairs_max_mean": max(
            (p["mean"] for p in pairs if p["a"] in chosen and p["b"] in chosen), default=None
        ),
    }
    _write(settings.output_dir / "task_diversity_report.json", report)
    log(f"diversity: selected {chosen}; not selected {skipped}")
    return report


def stage_validate(settings: Settings, log: Log, only: list[str] | None = None, run_id: str | None = None) -> dict:
    div = _read(settings.output_dir / "task_diversity_report.json") or stage_diversity(settings, log)
    targets = only or div["selected"]
    run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_root = settings.validation_dir / run_id
    version = harbor.harbor_version(settings)
    if version is None:
        raise RuntimeError(f"harbor CLI not found ({settings.harbor_bin}); pip install 'harbor==0.25.*'")
    results = {}
    specs = {s["slug"]: s for s in load_specs(settings)}
    for slug in targets:
        package = settings.packages_dir / slug
        log(f"[{slug}] harbor lint")
        lint = harbor.lint(package, settings, run_root / slug / "lint")
        entry = {"lint": lint}
        for agent in ("nop", "oracle"):
            log(f"[{slug}] harbor run -a {agent}")
            entry[agent] = harbor.run(package, agent, run_root / slug / agent, settings)
            log(f"[{slug}] {agent}: outcome={entry[agent]['outcome']} reward={entry[agent]['reward']}")
        entry["valid"] = lint["passed"] and entry["nop"]["matches_expectation"] and entry["oracle"]["matches_expectation"]
        entry["run_id"] = run_id
        _copy_baseline_evidence(settings, slug, run_root / slug / "baseline_untouched")
        entry["regression"] = regression.compare(run_root / slug / "baseline_untouched", entry, package)
        log(f"[{slug}] regression vs untouched baseline: {regression.summary_line(entry['regression'])}")
        results[slug] = entry
        # Re-run the quality gate with the lint result included.
        disc = _read(settings.output_dir / "feature_discovery.json")
        d_entry = next((c for c in disc["candidates"] if c.get("task_source") == slug), None)
        ref = _read(settings.output_dir / "reference" / f"{slug}.json")
        cls_full = _read(settings.output_dir / "classification" / f"{slug}.json") or {}
        cls_full["pass_to_pass"] = json.loads((package / "tests" / "pass_to_pass.json").read_text())["tests"]
        q = quality.evaluate(specs[slug], package, d_entry, ref, cls_full, lint, settings)
        q["harbor"] = {"nop": entry["nop"]["reward"], "oracle": entry["oracle"]["reward"], "valid": entry["valid"]}
        _write(settings.output_dir / "quality" / f"{slug}.json", q)
    run_summary = {
        "schema": "taskforge/validation/v1",
        "run_id": run_id,
        "generated_at": _now(),
        "harbor_version": version,
        "evidence_root": str(run_root),
        "tasks": results,
        "all_valid": all(r["valid"] for r in results.values()) and len(results) > 0,
    }
    _write(run_root / "validation_summary.json", run_summary)
    # The current report keeps the latest result of every task (a partial run
    # with --only must not hide the other tasks' results); each entry carries
    # the run it came from.
    previous = _read(settings.output_dir / "validation_report.json") or {}
    merged = {}
    for slug, entry in (previous.get("tasks") or {}).items():
        merged[slug] = {**entry, "run_id": entry.get("run_id", previous.get("run_id"))}
    merged.update(results)
    selected = div["selected"]
    report = {
        **run_summary,
        "tasks": merged,
        "runs": sorted({e["run_id"] for e in merged.values() if e.get("run_id")}),
        "selected": selected,
        "all_valid": bool(selected) and all(merged.get(s, {}).get("valid") for s in selected),
    }
    _write(settings.output_dir / "validation_report.json", report)
    with (settings.output_dir / "validation_history.jsonl").open("a") as fh:
        fh.write(json.dumps({
            "run_id": run_id, "at": report["generated_at"],
            "tasks": {s: {"lint": r["lint"]["passed"], "nop": r["nop"]["reward"], "oracle": r["oracle"]["reward"],
                          "nop_outcome": r["nop"]["outcome"], "oracle_outcome": r["oracle"]["outcome"]}
                      for s, r in results.items()},
        }) + "\n")
    return report


def _copy_baseline_evidence(settings: Settings, slug: str, dest: Path) -> None:
    """Keep the untouched-baseline classification run next to the Harbor runs."""
    src = settings.work_dir / "classification" / slug / "baseline"
    if not src.exists():
        return
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("regression_junit.xml", "regression-stdout.txt", "feature_junit.xml", "feature-stdout.txt", "grading.json"):
        if (src / name).exists():
            shutil.copy2(src / name, dest / name)


STAGES = ["analyze", "discover", "build", "diversity", "validate"]


def run_all(settings: Settings, log: Log, skip_validate: bool = False) -> dict:
    record = {"started_at": _now(), "stages": []}
    funcs = {
        "analyze": lambda: stage_analyze(settings, log),
        "discover": lambda: stage_discover(settings, log),
        "build": lambda: stage_build(settings, log),
        "diversity": lambda: stage_diversity(settings, log),
        "validate": lambda: stage_validate(settings, log),
    }
    for name in STAGES:
        if name == "validate" and skip_validate:
            record["stages"].append({"stage": name, "status": "skipped"})
            continue
        t0 = time.time()
        try:
            funcs[name]()
            record["stages"].append({"stage": name, "status": "ok", "seconds": round(time.time() - t0, 1)})
        except Exception as exc:
            record["stages"].append({
                "stage": name, "status": "error", "seconds": round(time.time() - t0, 1),
                "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-4000:],
            })
            log(f"stage {name} failed: {exc}")
            break
    record["finished_at"] = _now()
    record["ok"] = all(s["status"] in ("ok", "skipped") for s in record["stages"])
    _write(settings.output_dir / "pipeline_run.json", record)
    return record
