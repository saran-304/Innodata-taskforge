"""Regression comparison: untouched baseline vs NOP agent vs Oracle agent.

Reads the JUnit XML that each run wrote for Click's own test suite and
reports, per mode, which tests failed. Failures that already happen on the
untouched baseline are kept separate from failures that a run *introduced*.
"""

from __future__ import annotations

import json
from pathlib import Path

from taskforge.testgen import GRADER


def _failing(statuses: dict | None) -> set[str] | None:
    if statuses is None:
        return None
    return {t for t, s in statuses.items() if s == "failed"}


def _counts(statuses: dict | None) -> dict | None:
    if statuses is None:
        return None
    out: dict[str, int] = {}
    for s in statuses.values():
        out[s] = out.get(s, 0) + 1
    return out


def compare(baseline_dir: Path, entry: dict, package: Path) -> dict:
    p2p_file = package / "tests" / "pass_to_pass.json"
    p2p = set(json.loads(p2p_file.read_text())["tests"]) if p2p_file.exists() else set()
    modes = {"baseline": baseline_dir / "regression_junit.xml"}
    for agent in ("nop", "oracle"):
        trial = (entry.get(agent) or {}).get("trial_dir")
        modes[agent] = Path(trial) / "verifier" / "regression_junit.xml" if trial else None

    statuses = {m: (GRADER.load_statuses(p) if p else None) for m, p in modes.items()}
    failing = {m: _failing(s) for m, s in statuses.items()}
    base_fail = failing["baseline"]
    result: dict = {"pass_to_pass_total": len(p2p), "modes": {}}
    for mode in ("baseline", "nop", "oracle"):
        st, fl = statuses[mode], failing[mode]
        info = {
            "evidence": str(modes[mode]) if modes[mode] else None,
            "available": st is not None,
            "counts": _counts(st),
            "failing_count": len(fl) if fl is not None else None,
            "pass_to_pass_passed": sum(1 for t in p2p if st and st.get(t) == "passed") if st is not None else None,
        }
        if mode != "baseline" and fl is not None:
            if base_fail is not None:
                new = sorted(fl - base_fail)
                info["newly_failing_vs_baseline"] = new
                info["newly_failing_count"] = len(new)
                info["baseline_failures_still_failing"] = len(fl & base_fail)
            else:
                info["newly_failing_vs_baseline"] = None
        result["modes"][mode] = info
    result["baseline_failures"] = sorted(base_fail) if base_fail is not None else None
    result["baseline_failure_files"] = sorted({t.split("::")[0] for t in base_fail}) if base_fail else []
    ok_modes = [result["modes"][m] for m in ("nop", "oracle")]
    result["no_new_failures"] = (
        all(m.get("newly_failing_count") == 0 for m in ok_modes) if base_fail is not None and all(m["available"] for m in ok_modes) else None
    )
    return result


def summary_line(cmp: dict) -> str:
    parts = []
    for mode in ("baseline", "nop", "oracle"):
        m = cmp["modes"][mode]
        if not m["available"]:
            parts.append(f"{mode}: no evidence")
            continue
        extra = f", new failures {m['newly_failing_count']}" if "newly_failing_count" in m else ""
        parts.append(f"{mode}: p2p {m['pass_to_pass_passed']}/{cmp['pass_to_pass_total']}, failing {m['failing_count']}{extra}")
    return "; ".join(parts)
