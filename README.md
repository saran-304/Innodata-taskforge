# DEVFACTORY — AI developer platform and coding task factory

Innodata AI Hackathon 2026, Track 1 (Problem Statement 1) · Team VISION X. Built on the TaskForge pipeline.

DEVFACTORY has two modes:

- **Developer Workspace.** Import repositories (public by URL, or private ones through a GitHub App you install), explore and search them at any commit, read repository intelligence where every fact cites `file:line`, plan development tasks with acceptance criteria, and approve remote writes through a recorded permission gate.
- **Coding Task Factory.** TaskForge turns a real repository into validated, Harbor-ready feature-development tasks. It works on **pallets/click** at baseline commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Click 8.5.1). The results are below.

### What works today

| Area | State |
|---|---|
| Accounts, sessions, CSRF, workspaces, roles, audit log, jobs (SQLite or PostgreSQL) | Implemented and tested |
| Public repository import, bare clones, indexing, explorer, search, symbols, history, compare, intelligence | Implemented and tested (including a real clone of a public GitHub repository) |
| GitHub App: install/link (verified against the user's GitHub access), repository browser, private import, webhook, sync, unlink | Implemented and tested against a simulated GitHub API; **needs a real GitHub App** (DEPLOYMENT.md §7) |
| Task Manager, approval records and the approval gate (permission levels 1–5) | Implemented and tested |
| AI provider keys (Groq, Anthropic, Gemini) with a real connection test | Implemented; **no key was available**, so no real test has passed |
| **AI Engineer** (AI Agents): Gemini tool-calling agent that analyses a repository, discovers features, plans, implements in an isolated branch, runs the tests in a Docker sandbox, reviews; people approve the plan and the diff, commit, and (approval-gated) push and open a pull request | Implemented and tested end to end against a **simulated Gemini endpoint** (real SDK) with real git, indexing and Docker test runs; needs your Gemini key for real use ([AI_ENGINEER_PLAN.md](AI_ENGINEER_PLAN.md)) |
| Coding Workspace page, TaskProof gates, Benchmark Center, invitations, billing, merging pull requests | **Not implemented** (shown as planned in the app) |
| Factory pipeline, Harbor validation, legacy dashboard (`/factory`) | Implemented and validated (results below) |

Open `http://127.0.0.1:8000/` (landing), `/app` (DEVFACTORY) or `/factory` (legacy factory dashboard) after starting the server. Security controls are listed in [SECURITY.md](SECURITY.md).

## Results

The final numbers, run IDs and evidence paths are in [VALIDATION_REPORT.md](VALIDATION_REPORT.md) and [FINAL_REPORT.md](FINAL_REPORT.md). Everything comes from Harbor's own `result.json`, `reward.txt` and `grading.json` files, not from this README.

| # | Task | Feature |
|---|---|---|
| 1 | `click-retry-decorator` | `@click.retry(...)` decorator for command callbacks |
| 2 | `click-interactive-choice-prompt` | `click.prompt_choice()` numbered menu |
| 3 | `click-async-command-support` | `async def` command callbacks |
| 4 | `click-option-grouping` | `Option(group=...)` sections in `--help` |
| 5 | `click-manpage-generation` | `click.manpage` Unix man page generator |

Each task is a Harbor v0.25 package (`click-task-factory/harbor-tasks/<task>/`) that:
- passes `harbor lint`;
- scores **0.0** for the NOP agent and **1.0** for the Oracle agent;
- keeps every test of Click's own suite that passes on the untouched baseline passing.

A sixth package, `click-custom-help-sections`, is **rejected** by the quality gate and is not part of the submission.

## Pipeline

```
Analyze ─► Discover ─► Build (reference · package · classify · quality gate) ─► Diversity ─► Validate (Harbor) ─► Export
```

| Module | Output |
|---|---|
| A Repository analyzer | `repository_analysis.json`: baseline verified from git objects, AST and test inventory |
| B Feature discovery | `feature_discovery.json`: stored Groq batches, task sources and, optionally, live AI. Rules are executed against the baseline |
| C Diversity | `task_diversity_report.json`: five-dimension similarity; threshold mean 0.35 |
| D Reference engine | `reference/<task>.json`: checked in a clean worktree; `ruff --no-fix` uses Click's own configuration |
| E Test classifier | `fail_to_pass.json` and `pass_to_pass.json`, from running the baseline and the reference in Docker with `--network none` |
| F Quality gate | `quality/<task>.json`: 14 checks |
| G Harbor engine | `validation_report.json`: lint, NOP and Oracle, plus a regression comparison of baseline vs NOP vs Oracle |
| H Analytics | dashboard and `/api/*` |
| I Export | `submission/` and `submission.zip`, with per-file SHA-256 and a credential scan |

## Web application

The FastAPI backend and a responsive dashboard (desktop, tablet and phone) provide 10 pages:

| Page | What it shows or does |
|---|---|
| Overview | Live Docker and Harbor status, NOP and Oracle per task, recent jobs |
| Repository Analysis | |
| AI Feature Discovery | Provider status and a real connection test; candidate search and review |
| Task Factory | Every stage with logs, a persisted job history and retry |
| Generated Tasks | Spec, instructions, reference, tests, package file browser, download, evidence logs |
| Quality & Diversity | Including the baseline/NOP/Oracle regression comparison |
| Harbor Validation | |
| Evaluation Analytics | |
| Export Center | ZIP download and the SHA-256 file list |
| Documentation | |

Actions need an API token, or must come from localhost when no token is set. AI keys stay on the server.

```bash
cd click-task-factory
scripts/setup.sh && scripts/start.sh          # http://127.0.0.1:8000
scripts/test.sh                               # factory, API and security tests
```

DEVFACTORY browser test (server running with `TASKFORGE_ALLOW_LOCAL_REPOS=1` for the optional `file://` repository): `node tests_frontend/devfactory_smoke.js http://127.0.0.1:8000 [screenshots-dir] [file:///path/to/git/repo]`.

- **Windows:** use `scripts\setup.ps1`, `scripts\start.ps1` and `scripts\test.ps1`. These have not been verified on Windows; see [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md).
- **Deployment:** see [DEPLOYMENT.md](DEPLOYMENT.md). It covers the container for the web tier and a Docker host for Harbor validation. The app is not publicly deployed yet.

## Documents

| Document | Content |
|---|---|
| [FINAL_REPORT.md](FINAL_REPORT.md) | Hackathon submission report: problem, solution, results, limitations, AI disclosure |
| [PROJECT_AUDIT.md](PROJECT_AUDIT.md) | Audit of the completed branch before the web-app repair |
| [AUDIT_REPORT.md](AUDIT_REPORT.md) | Audit of the original project before the first repair |
| [DEVFACTORY_HANDOVER.md](DEVFACTORY_HANDOVER.md) | Current status of every DEVFACTORY feature, test results, required external actions |
| [DEVFACTORY_AUDIT_AND_PLAN.md](DEVFACTORY_AUDIT_AND_PLAN.md) | DEVFACTORY Phase 0 audit, gaps and plan |
| [SECURITY.md](SECURITY.md) | Security controls and where each is tested |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, Harbor package design, web application, DEVFACTORY platform |
| [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md) | CLI, file formats, REST API, verifier contract, models and tools used |
| [TASK_GENERATION_METHODOLOGY.md](TASK_GENERATION_METHODOLOGY.md) | How candidates, tests and selections are produced |
| [VALIDATION_REPORT.md](VALIDATION_REPORT.md) | Harbor evidence and regression comparison |
| [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md) | Linux, macOS and Windows setup |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Hosting options and production configuration |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) | Demo walkthrough |
| [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) | Known limitations |

## Models and tools

- **Groq `openai/gpt-oss-120b`** produced the stored AI discovery batches, before the audit. Live AI discovery is implemented but has not been run successfully, because no key was available.
- **Claude Code (Anthropic)** did the audit and wrote the pipeline code, the web application and the documentation. It also re-authored the reference implementations and tests for 4 of the 5 tasks.
- **Harbor 0.25.0, Docker and pytest** produced every reward reported here.

The full declaration is in [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md#models-and-tools-declaration).
