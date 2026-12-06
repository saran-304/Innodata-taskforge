# DEVFACTORY (TaskForge) — Architecture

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
| F Quality gate | `taskforge/quality.py` | 14 checks (feature vs bug fix, novelty evidence, baseline commit, patch applies, library-only, syntax, lint, instruction quality, tests detect missing feature, reference passes, regression valid, tests meaningful, package structure, harbor lint). Any blocking failure rejects the task. | `output/quality/<task>.json` |
| C Variation engine | `taskforge/diversity.py`, `similarity.py` | Five-dimension similarity (objective, behaviour, acceptance criteria, implementation symbols, tested APIs); greedy selection of five quality-accepted tasks that are not too similar. | `output/task_diversity_report.json` |
| G Harbor engine | `taskforge/harbor.py` | Runs `harbor lint`, `harbor run -a nop` and `harbor run -a oracle` (`-k 1 --no-delete -y`), parses Harbor's own `result.json`, `reward.txt`, `grading.json`; separates environment errors from test failures. | `validation/runs/<run>/<task>/…`, `output/validation_report.json`, `output/validation_history.jsonl` |
| Regression comparison | `taskforge/regression.py` | Compares Click's suite on the untouched baseline (classification run, copied into the Harbor run as `baseline_untouched/`), the NOP trial and the Oracle trial; failures already present on the baseline are reported separately from newly introduced ones. | `validation_report.json` → `tasks.<t>.regression` |
| H Reports | `taskforge/reports.py` | Aggregates outputs and legacy evidence for CLI/dashboard. | API responses |
| I Export | `taskforge/export.py` | Builds `submission/` and `submission.zip`; per-file SHA-256 with task/validation-run trace (`MANIFEST.json`, `SHA256SUMS.txt`); credential and forbidden-file scan aborts the export. | `submission/`, `submission.zip` |
| Backend | `backend/app/main.py` | FastAPI: JSON API over outputs; background jobs that run real stages (persisted, retryable); token auth; AI provider status/test; candidate reviews; package browser/download; evidence logs; system status; original pre-audit endpoints. | `http://localhost:8000` |
| Dashboard | `frontend/index.html` | 10 responsive views (desktop/tablet/phone); vanilla JS, no build step. | — |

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

## Web application

```
 browser ──HTTPS──► reverse proxy ──► uvicorn / FastAPI (backend/app/main.py)
                                         │  GET  /api/*        read JSON under output/, validation/runs/
                                         │  POST /api/actions/* (Bearer token) ─► job thread ─► taskforge.pipeline
                                         │                                        │
                                         │                                        ├─ git (baseline clone, worktrees)
                                         │                                        ├─ docker (classification)
                                         │                                        └─ harbor lint / run
                                         └─ output/jobs.json, candidate_reviews.json, ai_provider_tests.jsonl
```

* **Storage** (legacy factory dashboard): no database. Every result is a JSON/JSONL file written by the pipeline
  (`output/`) or by Harbor (`validation/runs/`); writes of the backend's own state use
  write-to-temp + atomic rename. All of it survives restarts; jobs that were running
  when the server stopped are marked `interrupted` and can be retried.
* **Concurrency**: one pipeline job at a time (HTTP 409 otherwise). Re-running a stage
  rebuilds its outputs in place (packages keyed by task slug; validation runs get new
  ids), so retries never duplicate tasks. A partial validation (`only`) merges into
  `validation_report.json` per task, each entry keeping its `run_id`.
* **Auth**: mutating endpoints require `Authorization: Bearer $TASKFORGE_API_TOKEN`
  (constant-time comparison); with no token configured they accept loopback clients
  only. `TASKFORGE_PROTECT_READS=1` protects reads too. Production mode refuses to
  start without a token.
* **Pre-flight**: build/validate/pipeline are refused (HTTP 503) when Docker or Harbor
  is not available, so a viewer deployment cannot overwrite results with
  environment errors.
* **AI providers**: `taskforge/llm.py` reads `GROQ_API_KEY` / `ANTHROPIC_API_KEY` on the
  server; `/api/ai/providers` reports presence only; `/api/ai/providers/{p}/test` makes
  one real request and records the outcome (no key material) in
  `output/ai_provider_tests.jsonl`. Discovery runs in `auto`, `stored` (batch replay
  only) or `live` (fails without a working key) mode; the report records which.

Deployment topology (web tier vs. validation worker) is described in
[DEPLOYMENT.md](DEPLOYMENT.md).

## DEVFACTORY platform

DEVFACTORY is a modular monolith on top of the factory. The factory pipeline (`taskforge/`), its dashboard (`/factory`) and its JSON evidence are unchanged; the platform adds accounts, workspaces, repositories, development tasks and approvals under `/api/v1`, with a database.

```
 browser ── / (landing)   /app (SPA, ES modules, strict CSP)   /factory (legacy dashboard)
    │  session cookie (HttpOnly) + CSRF header
    ▼
 FastAPI  backend/app/main.py ── app/saas/app_setup.py registers the /api/v1 routers
    │  routes_auth        accounts, sessions, password reset
    │  routes_workspaces  workspaces, members, roles, dashboard, audit, jobs, usage
    │  routes_repos       import, snapshot, tree, file, search, symbols, log, compare, intelligence
    │  routes_github      GitHub OAuth (optional, public repositories)
    │  routes_github_app  GitHub App install/link/sync/unlink, installation repo browser, webhook
    │  routes_devtasks    Task Manager (DF-n tasks, AC-n criteria, comments, events)
    │  routes_approvals   approval records and require_approval() gate for remote writes
    │  routes_tasks       factory tasks and Harbor runs registered into a workspace (read-only)
    │  routes_ai          per-workspace AI keys (encrypted) and real connection tests
    ▼
 SQLAlchemy 2 ── SQLite (default, data/taskforge.db) or PostgreSQL (DATABASE_URL); Alembic migrations
    │
 jobs table ◄── worker (in the API process, or `python -m app.saas.cli worker`)
                  └─ repo_jobs: gitsafe (hardened bare clone/fetch) ─► indexer (reads blobs, never runs code)
 GitHub ◄── github_app.py: RS256 App JWT → installation tokens (encrypted cache, 1 h); user-to-server tokens
```

**Data model** (`app/saas/models.py`): `User`, `AuthSession`, `PasswordResetToken`, `Workspace`, `WorkspaceMember` (owner/admin/member/viewer), `AuditLog`, `Job`, `UsageRecord`, `GithubConnection`, `OAuthState`, `GithubInstallation`, `ConnectedRepository` (+ `installation_id`), `RepositoryCommit`, `RepositoryIndex`, `RepositoryFile`, `BlobAnalysis` (per blob and analyser version, so unchanged files are reused across commits; symbols are stored in it), `CodingTask` (factory tasks), `ValidationRun`, `ValidationResult`, `AIProviderConnection`, `DevTask`, `DevTaskEvent`, `Approval`. Migrations: `0001_initial`, `0002_devfactory` (additive).

**Repository intelligence** separates facts from heuristics: languages, files, symbols, imports, dependency manifests, test files and entry points are extracted from blobs at a pinned commit and cite `file:line`; risk findings are rule-based and labelled as such; nothing is attributed to AI.

**Permission levels** (shown in Pull Requests): 1 read, 2 local workspace, 3 branches and pushes (never the default branch), 4 pull requests, 5 merge (owner/admin). Each remote write needs an `Approval` row that matches repository, action, target branch and subject hash, is unexpired and unrevoked, and is consumed if single-use; `require_approval()` also re-checks the installation's real GitHub permissions at execution time. Write endpoints themselves are not implemented yet.

**Frontend** (`frontend/site/`): `index.html` (landing) and `app.html` load only same-origin files; `assets/js/app.js` is a hash router with page modules in `assets/js/pages/`. All DOM text is set with `textContent`; styles go through the CSSOM, so the CSP needs no `'unsafe-inline'`.

**Not built:** the coding workspace, Benchmark Center, e-mail invitations, billing. (The AI Engineer and task generation for imported repositories are described below.)

## Task factory for imported repositories (Generate Tasks)

```
 import repository ─► factory session (pinned commit)
   1 environment   factory.baseline   existing suite in the sandbox → regression set (no Gemini)
   2 analyse       agent.analyse      Gemini, read-only tools, evidence-checked summary
   3 discover      factory.discover   Gemini proposes candidates (each cites real files); near-duplicates of
                                      existing tasks are dropped; a person may add their own
   4 select        (person)           up to 5 per run
   5 generate      factory.generate   per candidate, isolated clone on devfactory/task-<slug>:
                                        Gemini (read/write tools) writes the reference in the repo's code and a
                                        NEW feature-test file, submits a structured spec (requirements,
                                        acceptance criteria → test names, constraints, interface, difficulty)
                                        server: split_change → static checks → validate():
                                          NOP (feature tests on the base: must fail)
                                          Oracle + regression (reference, full suite)
                                          repeat run (determinism)
                                          wrong solutions (file- and region-level reverts must be rejected)
                                          duplicate (TF-IDF cosine and file overlap vs. other tasks)
                                        failed → one repair round with the server's report (same checks)
   6 package       factory_package    Harbor layout + evidence; the patch must reproduce the reference byte
                                      for byte; deps vendored as a tarball when they fit
   ↺ re-validate   factory.validate   all checks again from stored sources on a fresh copy of the commit
```

Code: `app/saas/factory_gen.py` (job handlers, checks, recording), `factory_package.py` (Harbor package, JSON/Markdown evidence, zip), `routes_factory.py` (`/api/v1/workspaces/{id}/factory/*`, `/tasks/{id}/validate|files|export.json|export.md|package.zip`, workspace exports, overview counts), `sandbox.py` (Docker runs, per-test results from pytest's `-rA` summary merged with JUnit timings). Sessions reuse `agent_sessions` (`purpose = "factory"`, migration `0004_task_factory`); tasks are `coding_tasks` rows with `source = "generated"`; every attempt and re-validation is a `validation_runs` + `validation_results` row with its evidence file under `<data>/factory/<session>/tasks/<slug>/evidence/`.

The model's output is never trusted for validity: it cannot set a task's status, and the gates are computed only from the server's sandbox runs.

**Package layout** (checked with Harbor 0.25: lint passes, NOP 0.0, Oracle 1.0): `task.toml` (`network_mode = "no-network"`, separate verifier), `instruction.md` (requirements and criteria, no tests), `environment/Dockerfile` + `repo.tar.gz` (starting commit) + `deps.tar.gz` (or `requirements.txt`) + `BASELINE.json`, `tests/test.sh`, `tests/test_outputs.py` (the feature tests), `tests/grade.py`, `tests/fail_to_pass.json`, `tests/pass_to_pass.json`, `solution/solve.sh` + `solution.patch`, `README.md`, `evidence/validation.{json,md}`.

**Local demo mode** (`app/saas/demo.py`, `POST /api/v1/auth/demo`): see SECURITY.md.
