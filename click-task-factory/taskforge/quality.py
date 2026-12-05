"""Module F - Task quality gate.

Each check is computed from artifacts produced by earlier stages; a task is
accepted only if every blocking check passes.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from taskforge.builder import missing_files
from taskforge.config import Settings
from taskforge.discovery import BUGFIX_PATTERN

MIN_FAIL_TO_PASS = 3
MIN_PASS_TO_PASS = 1000


def _check(passed: bool | None, detail, blocking: bool = True) -> dict:
    return {"passed": passed, "blocking": blocking, "detail": detail}


def evaluate(
    spec: dict,
    package: Path,
    discovery_entry: dict | None,
    reference: dict,
    classification: dict,
    lint: dict | None,
    settings: Settings,
) -> dict:
    checks: dict[str, dict] = {}
    instruction = (package / "instruction.md").read_text(encoding="utf-8")

    # 1. feature, not bug fix
    wording = BUGFIX_PATTERN.findall(spec["title"] + " " + spec.get("proposed_behavior", ""))
    new_api = reference.get("added_symbols", [])
    checks["is_feature_not_bugfix"] = _check(
        not wording and reference.get("added_lines", 0) > reference.get("removed_lines", 0),
        {"bugfix_words": wording, "added_symbols": new_api,
         "added_lines": reference.get("added_lines"), "removed_lines": reference.get("removed_lines")},
    )

    # 2. not already upstream (executable probes at baseline)
    if discovery_entry is None:
        checks["not_existing_upstream"] = _check(False, "candidate missing from discovery report")
    else:
        checks["not_existing_upstream"] = _check(
            discovery_entry.get("novelty_verified", False) and discovery_entry["status"] == "accepted",
            {"status": discovery_entry["status"], "evidence": [e["evidence"] for e in discovery_entry["novelty_evidence"]],
             "reasons": discovery_entry["rejection_reasons"]},
        )

    # 3. correct baseline everywhere
    toml = tomllib.loads((package / "task.toml").read_text())
    import json

    manifest = json.loads((package / "environment" / "BASELINE.json").read_text())
    dockerfile = (package / "environment" / "Dockerfile").read_text()
    checks["baseline_commit"] = _check(
        toml["metadata"].get("base_commit") == settings.baseline_commit
        and manifest.get("commit") == settings.baseline_commit
        and manifest.get("tree_verified") is True
        and settings.baseline_commit in dockerfile
        and settings.baseline_commit in toml["task"]["description"],
        {"task.toml": toml["metadata"].get("base_commit"), "BASELINE.json": manifest.get("commit"),
         "archive_tree_verified": manifest.get("tree_verified")},
    )

    # 4. reference patch
    checks["reference_patch_applies"] = _check(
        reference["checks"].get("git_apply_check", {}).get("passed", False),
        reference["checks"].get("git_apply_check", {}).get("detail"),
    )
    checks["reference_only_library_files"] = _check(
        reference["checks"]["only_library_files"]["passed"], reference["checks"]["only_library_files"]["detail"]
    )
    checks["reference_syntax"] = _check(
        reference["checks"].get("syntax", {}).get("passed", False), reference["checks"].get("syntax", {}).get("detail")
    )
    ruff = reference["checks"].get("ruff_check", {})
    checks["reference_lint"] = _check(ruff.get("passed"), ruff.get("detail"), blocking=False)

    # 5. instruction quality
    leaks = [w for w in ("test_outputs", "fail_to_pass", "solution.patch", "reference.patch") if w in instruction]
    has_list = len(re.findall(r"^\s*(?:\d+\.|-)\s+", instruction, flags=re.M)) >= 3
    checks["instruction_quality"] = _check(
        len(instruction) >= 400 and has_list and not leaks and not instruction.startswith("﻿"),
        {"chars": len(instruction), "requirement_items": has_list, "leaks": leaks},
    )

    # 6-8. tests by execution
    if not classification.get("ok"):
        for name in ("tests_detect_missing_feature", "reference_passes_feature_tests", "regression_suite_valid", "tests_meaningful"):
            checks[name] = _check(False, classification.get("environment_errors"))
    else:
        f2p = classification["fail_to_pass"]
        checks["tests_detect_missing_feature"] = _check(
            not classification["feature_tests_passing_on_baseline"] and len(f2p) >= MIN_FAIL_TO_PASS,
            {"fail_to_pass": len(f2p), "passing_on_baseline": classification["feature_tests_passing_on_baseline"]},
        )
        checks["reference_passes_feature_tests"] = _check(
            not classification["feature_tests_failing_with_reference"],
            classification["feature_tests_failing_with_reference"],
        )
        checks["regression_suite_valid"] = _check(
            not classification["regression_broken_by_reference"] and len(classification["pass_to_pass"]) >= MIN_PASS_TO_PASS,
            {"pass_to_pass": len(classification["pass_to_pass"]),
             "broken_by_reference": classification["regression_broken_by_reference"][:20],
             "baseline_counts": classification["baseline_counts"]["regression"]},
        )
        checks["tests_meaningful"] = _check(
            not classification["trivial_tests"] and len(classification["source_test_functions"]) >= MIN_FAIL_TO_PASS,
            {"trivial_tests": classification["trivial_tests"], "test_functions": len(classification["source_test_functions"])},
        )

    # 9. package structure + harbor lint
    missing = missing_files(package)
    checks["package_structure"] = _check(not missing, missing or "all required files present")
    if lint is not None:
        checks["harbor_lint"] = _check(lint.get("passed"), lint.get("findings"))

    blocking_failed = [k for k, v in checks.items() if v["blocking"] and v["passed"] is not True]
    scored = [v for v in checks.values() if v["passed"] is not None]
    score = round(100 * sum(1 for v in scored if v["passed"]) / max(len(scored), 1), 1)
    return {
        "task": spec["slug"],
        "accepted": not blocking_failed,
        "score": score,
        "blocking_failures": blocking_failed,
        "checks": checks,
    }
