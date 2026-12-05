"""Grade a TaskForge verifier run from CTRF reports. Standard library only."""

import argparse
import json
from pathlib import Path


def test_id(case):
    """Stable id from a JUnit <testcase>: 'tests/test_x.py::test_name[param]'."""
    classname = case.get("classname", "")
    file_part, _, cls = classname, "", ""
    parts = classname.split(".")
    # pytest writes classname as dotted module path (+ class); rebuild a path-like id.
    for i in range(len(parts), 0, -1):
        if parts[i - 1].startswith("test"):
            file_part = "/".join(parts[:i]) + ".py"
            cls = "::".join(parts[i:])
            break
    pieces = [file_part] + ([cls] if cls else []) + [case.get("name", "")]
    return "::".join(pieces)


def load_statuses(path):
    """Map test id -> passed|failed|skipped from a pytest JUnit XML file."""
    import xml.etree.ElementTree as ET

    p = Path(path)
    if not p.exists():
        return None
    statuses = {}
    for case in ET.parse(p).getroot().iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        tid = test_id(case)
        # A test reported twice (e.g. call failed and teardown errored) is failed.
        if statuses.get(tid) == "failed":
            continue
        statuses[tid] = status
    return statuses


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fail-to-pass", required=True)
    ap.add_argument("--pass-to-pass", required=True)
    ap.add_argument("--feature-report", required=True)
    ap.add_argument("--regression-report", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()

    f2p = json.loads(Path(a.fail_to_pass).read_text())["tests"]
    p2p = json.loads(Path(a.pass_to_pass).read_text())["tests"]
    feature = load_statuses(a.feature_report)
    regression = load_statuses(a.regression_report)

    errors = []
    if feature is None:
        errors.append("feature CTRF report missing")
        feature = {}
    if regression is None:
        errors.append("regression CTRF report missing")
        regression = {}

    f2p_failed = [t for t in f2p if feature.get(t) != "passed"]
    p2p_failed = [t for t in p2p if regression.get(t) != "passed"]
    reward = 1 if not (errors or f2p_failed or p2p_failed) else 0

    summary = {
        "reward": reward,
        "errors": errors,
        "fail_to_pass": {"total": len(f2p), "passed": len(f2p) - len(f2p_failed), "failed": f2p_failed},
        "pass_to_pass": {
            "total": len(p2p),
            "passed": len(p2p) - len(p2p_failed),
            "failed": p2p_failed[:200],
            "failed_count": len(p2p_failed),
        },
    }
    out = Path(a.out_dir)
    (out / "grading.json").write_text(json.dumps(summary, indent=2))
    (out / "reward.txt").write_text(f"{reward}\n")
    print(
        f"fail_to_pass {summary['fail_to_pass']['passed']}/{len(f2p)} passed; "
        f"pass_to_pass {summary['pass_to_pass']['passed']}/{len(p2p)} passed; reward={reward}"
    )
    for msg in errors:
        print("ERROR:", msg)


if __name__ == "__main__":
    main()
