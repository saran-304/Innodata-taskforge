# DEVFACTORY — AI-Powered Coding Task Factory

Innodata AI Hackathon 2026, Track 1 (Problem Statement 1: Coding Task Factory) · Team VISION X. Built on the TaskForge pipeline.

**Turn real software repositories into validated coding challenges for evaluating AI coding systems.**

DEVFACTORY imports a repository, pins a commit, runs its existing test suite in an isolated Docker sandbox, and generates tasks. Each task comes with a requirement-level specification, a reference implementation in the repository's own code, new feature tests, the repository's regression tests, the exact starting commit and the server's validation evidence. An AI model (Gemini) proposes; **the server decides**. A task is valid only when DEVFACTORY's own sandbox runs show that:

| Check | Rule |
|---|---|
| Static | files, syntax, complete spec, every acceptance criterion mapped to existing feature tests (≥ 3 tests) |
| NOP | the feature tests fail on the starting commit |
| Oracle | the feature tests pass with the reference |
| Regression | every test that passed at the starting commit still passes |
| Repeat run | the feature tests pass again (determinism) |
| Wrong solutions | partial reverts of the reference (file- and region-level) are rejected |
| Near-duplicate | not too similar to another task in the workspace |

Failed tasks get one repair round with the server's report; the rejected attempt stays in the evidence. Every task exports as a Harbor package (`task.toml`, `instruction.md`, `environment/Dockerfile`, `tests/test.sh`, `tests/test_outputs.py`, `solution/solve.sh`, `README.md`) plus JSON and Markdown evidence. A generated package was checked with Harbor 0.25: lint passes, NOP 0.0, Oracle 1.0.

### Judge path

1. `docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build`, with `DEVFACTORY_DEMO_MODE=1` and `DEVFACTORY_DEMO_ALLOW_PRODUCTION=1` in `.env` (localhost only; see [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md#hackathon-demo-with-docker-compose-windows-macos-linux) and [SECURITY.md](SECURITY.md)).
2. http://localhost:8000/ → **Try Sample Repository** (pallets/click, pinned) or **Open Workspace**.
3. Settings → AI providers: add a Gemini key and test the connection.
4. **Generate Tasks**: test environment → analyse → discover → select → generate.
5. **Task Library** / **Validation**: every check, every sandbox run and its log. **Evidence & Exports**: packages, JSON, Markdown.

### Status

| Area | Status |
|---|---|
| Repository import (public URL), indexing, explorer, search | Working; tested, including a real public clone |
| Generate Tasks: baseline, analysis, discovery, generation, validation, repair, re-validation, packages, exports | Working, for **Python repositories with pytest**; tested end to end with real sandbox runs and a **simulated Gemini endpoint** (real SDK). Needs your Gemini key for real output: no real Gemini request was made during development |
| Docker Compose with the sandbox override | Image, worker Docker access and a sandbox run from the worker verified in a Linux container; **not yet run on Docker Desktop for Windows** |
| Local demo mode | Working; tested (refused for proxied, non-local and cross-site requests) |
| Private repositories via GitHub App | Implemented, tested against a simulated GitHub API; needs a real GitHub App |
| AI Engineer (secondary tool: plan, implement, test, review development changes with approvals) | Working against a simulated Gemini endpoint |
| Built-in Click factory (5 Harbor tasks, recorded NOP/Oracle runs) | Working; results below |
| Other languages than Python, Benchmark Center, billing | Not implemented |

Open `http://127.0.0.1:8000/` (product page), `/app` (DEVFACTORY) or `/factory` (legacy Click factory dashboard). Security controls: [SECURITY.md](SECURITY.md). Audit and status of this upgrade: [docs/DEVFACTORY_HACKATHON_AUDIT.md](docs/DEVFACTORY_HACKATHON_AUDIT.md).

## Built-in Click factory

The original TaskForge pipeline turns **pallets/click** at baseline commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Click 8.5.1) into five Harbor tasks. Its tasks and recorded Harbor runs can be registered read-only in the Task Library.

### Results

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

### Pipeline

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

### Legacy factory dashboard (`/factory`)

The legacy dashboard (desktop, tablet and phone) runs the Click pipeline stages on 10 pages:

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

Browser tests (Node.js + Playwright):

- Judge path, against the test-only server with a simulated Gemini endpoint and real sandbox runs: `DEVFACTORY_DEMO_MODE=1 python tests_frontend/ai_engineer_server.py 8765`, then `node tests_frontend/factory_ui.js http://127.0.0.1:8765`.
- AI Engineer: `node tests_frontend/ai_engineer_ui.js http://127.0.0.1:8765` (server started without demo mode).
- Whole app (server running with `TASKFORGE_ALLOW_LOCAL_REPOS=1` for the optional `file://` repository): `node tests_frontend/devfactory_smoke.js http://127.0.0.1:8000 [screenshots-dir] [file:///path/to/git/repo]`.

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
- **Claude Code (Anthropic)** did the audit and wrote the pipeline code, the web application (including task generation) and the documentation. It also re-authored the reference implementations and tests for 4 of the 5 Click tasks.
- **Google Gemini** (your key) writes generated tasks' specifications, references and feature tests at run time; the server validates them. The landing-page screenshot comes from the browser test, where Gemini's replies are simulated and the validation runs are real.
- **Harbor 0.25.0, Docker and pytest** produced every reward reported here.

The full declaration is in [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md#models-and-tools-declaration).
