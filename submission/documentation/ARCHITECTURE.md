# TaskForge AI — Architecture

## Problem

Innodata PS1 asks for a *factory* that turns one repository (`pallets/click` at
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) into five substantively different
feature-development tasks, each a Harbor v0.25 package that scores 0.0 for a
do-nothing agent (NOP) and 1.0 for the reference solution (Oracle).

## Overview

```
                 ┌──────────────────────── click-task-factory/ ─────────────────────────┐
 pallets/click ─►│ A analyzer ─► B discovery ─► D reference ─► builder ─► E classifier  │
 @ cf19179e      │  (git show)    (AI batches,    (git apply,   (Harbor     (Docker,      │
                 │                 task sources,   syntax,       package)    --network   │
                 │                 live LLM opt.)  ruff)                     none)       │
                 │                       │                                    │          │
                 │                       ▼                                    ▼          │
                 │               F quality gate ◄──────────────────── fail_to_pass /     │
                 │                       │                            pass_to_pass       │
                 │                       ▼                                               │
                 │               C diversity + selection (5) ─► G Harbor engine          │
                 │                                              (lint, NOP, Oracle)      │
                 │                                                     │                 │
                 │      H reports  ◄────────────── output/*.json ◄─────┘                 │
                 │      I export ─► ../submission/                                       │
                 │      FastAPI backend + dashboard (frontend/index.html)                │
                 └───────────────────────────────────────────────────────────────────────┘
```

Every stage reads the previous stage's JSON from `click-task-factory/output/`
and writes its own, so a stage can be re-run on its own (`python -m taskforge <stage>`)
and the dashboard only ever shows files the pipeline actually produced.

## Components

| Module | File | Responsibility | Output |
|---|---|---|---|
| A Repository analyzer | `taskforge/analyzer.py` | Verifies the baseline commit, reads `pyproject.toml`, AST inventory of every `src/click` module, test inventory, extension points. Reads blobs with `git show <commit>:<path>` — never a working tree. | `output/repository_analysis.json` |
| B Feature discovery | `taskforge/discovery.py`, `probes.py`, `llm.py` | Loads candidates from the stored Groq `openai/gpt-oss-120b` batches, the task-source specs and (optionally) a live LLM. Deterministic validation: schema, bug-fix wording, unrelated modules, executable novelty probes against the baseline, duplicate/lineage merge. | `output/feature_discovery.json` |
| D Reference engine | `taskforge/reference.py` | Clean detached worktree of the baseline; `git apply --check`; only `src/click/**` may change; `py_compile`; `ruff check` / `ruff format --check` (non-blocking). | `output/reference/<task>.json` |
| Builder | `taskforge/builder.py`, `templates/` | Writes the Harbor package: `task.toml`, `instruction.md`, offline `environment/` (baseline `git archive`, verified blob-by-blob, plus pinned wheels), `solution/` (patch + stdlib applier + `solve.sh`), `tests/` (feature tests, grader, `test.sh`). | `harbor-tasks/<task>/` |
| E Test classifier | `taskforge/testgen.py` | Builds the package image and runs the verifier twice in Docker with `--network none`: untouched baseline and after `solve.sh`. Derives `fail_to_pass` (fail on baseline, pass with reference) and `pass_to_pass` (regression tests passing in both). | `tests/fail_to_pass.json`, `tests/pass_to_pass.json`, `output/classification/<task>.json` |
| F Quality gate | `taskforge/quality.py` | 13 checks (feature vs bug fix, novelty evidence, baseline commit, patch applies, library-only, syntax, lint, instruction quality, tests detect missing feature, reference passes, regression valid, tests meaningful, package structure, harbor lint). Any blocking failure rejects the task. | `output/quality/<task>.json` |
| C Variation engine | `taskforge/diversity.py`, `similarity.py` | Five-dimension similarity (objective, behaviour, acceptance criteria, implementation symbols, tested APIs); greedy selection of five quality-accepted tasks that are not too similar. | `output/task_diversity_report.json` |
| G Harbor engine | `taskforge/harbor.py` | Runs `harbor lint`, `harbor run -a nop` and `harbor run -a oracle` (`-k 1 --no-delete -y`), parses Harbor's own `result.json`, `reward.txt`, `grading.json`; separates environment errors from test failures. | `validation/runs/<run>/<task>/…`, `output/validation_report.json`, `output/validation_history.jsonl` |
| H Reports | `taskforge/reports.py` | Aggregates outputs and legacy evidence for CLI/dashboard. | API responses |
| I Export | `taskforge/export.py` | Builds `submission/` with manifest + SHA-256, credential scan. | `submission/` |
| Backend | `backend/app/main.py` | FastAPI: JSON API over outputs, background jobs that run real stages, original pre-audit endpoints. | `http://localhost:8000` |
| Dashboard | `frontend/index.html` | 10 views; vanilla JS, no build step. | — |

## Harbor package design

```
harbor-tasks/<task>/
├── task.toml              schema 1.4, artifacts = ["/app/src"], verifier.environment_mode = "separate"
├── instruction.md
├── environment/
│   ├── Dockerfile         FROM python:3.12-slim@sha256:5b5fe8…; offline pip install from wheels/
│   ├── click-baseline.tar.gz   git archive of cf19179e (every blob hash verified)
│   ├── BASELINE.json      commit, archive sha256, tree_verified
│   └── wheels/            pytest 8.4.1, pytest-json-ctrf 0.3.5, flit_core 3.12.0 + deps
├── solution/
│   ├── solve.sh           apply_patch.py --check, then apply
│   ├── solution.patch     reference implementation (git diff vs baseline)
│   └── apply_patch.py     stdlib unified-diff applier (image has no git)
└── tests/
    ├── test.sh            feature tests + full Click regression suite, then grade.py
    ├── test_outputs.py    feature tests
    ├── grade.py           JUnit-XML grader → reward.txt, grading.json
    ├── fail_to_pass.json
    └── pass_to_pass.json
```

Why **separate** verifier mode with `artifacts = ["/app/src"]`:

* `harbor lint` flags shared verifiers (`shared-verifier` rule); the pre-audit manpage
  task used shared mode.
* Only the library source is carried from the agent container to a fresh verifier
  container. The agent cannot change the regression tests, `pyproject.toml` or the
  graders — the verifier always uses the pristine baseline copies.
* The async task's original Oracle failure was exactly a separate-mode verifier with
  no artifact transfer; declaring the artifact fixes it.

Reward = 1 iff every `fail_to_pass` test passes **and** every `pass_to_pass` regression
test passes (grader reads JUnit XML so parametrised ids are exact; CTRF is still written
for Harbor tooling).

## Technology stack

Python 3.11+ (factory), Python 3.12 (task images), Git, Docker + Docker Compose,
Harbor 0.25.0, pytest 8.4.1, FastAPI/uvicorn, vanilla HTML/JS. Optional LLM:
Anthropic or Groq through `taskforge/llm.py` (keys only from environment variables).
