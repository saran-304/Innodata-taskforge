# TaskForge AI — Automated Software Engineering Benchmark Factory

Innodata AI Hackathon, Problem Statement 1.

TaskForge turns a real repository into validated, Harbor-ready software-engineering
benchmark tasks. It works on **pallets/click** at baseline commit
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Click 8.5.1).

## Result (run `20261205-final`)

| # | Task | Feature | `harbor lint` | NOP | Oracle | fail_to_pass | pass_to_pass |
|---|---|---|---|---|---|---|---|
| 1 | `click-retry-decorator` | `@click.retry(...)` decorator for command callbacks | pass | 0.0 | 1.0 | 15 | 2410 |
| 2 | `click-interactive-choice-prompt` | `click.prompt_choice()` numbered menu | pass | 0.0 | 1.0 | 14 | 2410 |
| 3 | `click-async-command-support` | `async def` command callbacks | pass | 0.0 | 1.0 | 10 | 2410 |
| 4 | `click-option-grouping` | `Option(group=...)` sections in `--help` | pass | 0.0 | 1.0 | 8 | 2410 |
| 5 | `click-manpage-generation` | `click.manpage` Unix man page generator | pass | 0.0 | 1.0 | 5 | 2410 |

The evidence and how each value was checked are in [VALIDATION_REPORT.md](VALIDATION_REPORT.md).
What was broken before this work, and what was kept, is in [AUDIT_REPORT.md](AUDIT_REPORT.md).

## Pipeline

```
A analyze ─► B discover ─► D reference ─► package ─► E classify ─► F quality gate ─► C diversity ─► G Harbor ─► H analytics ─► I export
```

Each stage writes JSON to `click-task-factory/output/`. The dashboard and the docs read only those files; no figure is typed in by hand.

| Module | Output |
|---|---|
| A Repository analyzer | `repository_analysis.json`: baseline verified from git objects, AST inventory, test inventory, extension points |
| B Feature discovery | `feature_discovery.json`: 18 candidates. 9 accepted, 6 merged, 2 rejected by probes executed on the baseline, 1 needs_probe |
| C Diversity | `task_diversity_report.json`: compares tasks on 5 dimensions; the most similar pair of selected tasks scores a mean of 0.133 (threshold 0.35) |
| D Reference engine | `reference/<task>.json`: checked in a clean worktree; the patch touches only `src/click/` |
| E Test generator | `fail_to_pass.json` and `pass_to_pass.json`, derived from running the baseline and the reference in Docker with `--network none` |
| F Quality gate | `quality/<task>.json`: 14 checks. `click-custom-help-sections` is rejected on executed evidence |
| G Harbor engine | `validation_report.json`: lint, NOP and Oracle results, plus the evidence paths |
| H Analytics | dashboard (10 pages) and `/api/*` |
| I Export | `submission/` with a SHA-256 `MANIFEST.json` and a credential scan |

## Quick start

```bash
cd click-task-factory
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q tests_pipeline              # factory unit and API tests
python -m taskforge all                         # full pipeline, including Harbor (about 20 min)
cd backend && python -m uvicorn app.main:app --port 8000   # dashboard at http://localhost:8000
```

Requires Docker with Compose v2 and Harbor 0.25.x. Full instructions are in [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md).

## Documents

| Document | Content |
|---|---|
| [AUDIT_REPORT.md](AUDIT_REPORT.md) | state of the project before this work, with root causes |
| [ARCHITECTURE.md](ARCHITECTURE.md) | components and data flow |
| [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md) | CLI, file formats, API, verifier contract, models and tools used |
| [TASK_GENERATION_METHODOLOGY.md](TASK_GENERATION_METHODOLOGY.md) | how candidates, tests and selections are produced |
| [VALIDATION_REPORT.md](VALIDATION_REPORT.md) | Harbor evidence |
| [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md) | setup |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) | 8-minute demo |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | known limitations |

## Models and tools

- **Discovery:** Groq `openai/gpt-oss-120b` produced the stored AI discovery batches.
- **Engineering work:** Claude Code (Anthropic) did the audit, wrote the pipeline code and the documentation, and re-authored the reference implementations and tests for 4 of the 5 tasks. The manpage task is preserved from the original work.
- **Validation:** Harbor 0.25.0, Docker and pytest.

The full declaration is in [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md#models-and-tools-declaration).
