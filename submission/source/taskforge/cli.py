"""Command-line interface: ``python -m taskforge <command>``."""

from __future__ import annotations

import argparse
import json
import sys

from taskforge import pipeline
from taskforge.config import Settings, load_env_file


def _log(msg: str) -> None:
    print(f"[taskforge] {msg}", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="taskforge", description="TaskForge AI - Coding Task Factory for pallets/click")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("analyze", help="Module A: verify baseline and write repository_analysis.json")
    sub.add_parser("discover", help="Module B: validate feature candidates")
    b = sub.add_parser("build", help="Modules D/E/F: reference checks, packaging, test classification, quality gate")
    b.add_argument("--only", nargs="*")
    sub.add_parser("diversity", help="Module C: similarity analysis and selection of five tasks")
    v = sub.add_parser("validate", help="Module G: harbor lint + NOP + Oracle")
    v.add_argument("--only", nargs="*")
    v.add_argument("--run-id")
    sub.add_parser("export", help="Module I: assemble submission/")
    a = sub.add_parser("all", help="run every stage")
    a.add_argument("--skip-validate", action="store_true")
    sub.add_parser("status", help="print a summary of the latest outputs")
    args = ap.parse_args(argv)

    load_env_file()
    settings = Settings.from_env()
    if args.cmd == "analyze":
        pipeline.stage_analyze(settings, _log)
    elif args.cmd == "discover":
        pipeline.stage_discover(settings, _log)
    elif args.cmd == "build":
        pipeline.stage_build(settings, _log, args.only)
    elif args.cmd == "diversity":
        pipeline.stage_diversity(settings, _log)
    elif args.cmd == "validate":
        report = pipeline.stage_validate(settings, _log, args.only, args.run_id)
        return 0 if report["all_valid"] else 1
    elif args.cmd == "export":
        from taskforge import export

        path = export.export(settings, _log)
        _log(f"submission written to {path}")
    elif args.cmd == "all":
        record = pipeline.run_all(settings, _log, args.skip_validate)
        return 0 if record["ok"] else 1
    elif args.cmd == "status":
        from taskforge import reports

        json.dump(reports.overview(settings), sys.stdout, indent=2)
        print()
    return 0
