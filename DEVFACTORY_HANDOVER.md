# DEVFACTORY — Handover (2026-12-06)

Branch `claude/devfactory-platform-20261206` (local, **not pushed**). Commits on top of `8aa5e32` (the validated TaskForge submission):

| Commit | Content |
|---|---|
| `fdb90e3` | Platform foundation: accounts, sessions, workspaces, roles, audit, job queue, database + migrations, repository import, bare clones, indexing, intelligence, factory registration, AI provider keys. Tagged `backup/pre-devfactory-fdb90e3` |
| `31ae852` | GitHub App installations, Task Manager, approval records and gate, commit compare, migration `0002_devfactory` |
| `b0f0d55` | DEVFACTORY application UI, landing page, branding, strict CSP, compose (web + worker + optional Postgres), docs |

Backups: `/home/user/backup/innodata-taskforge-fdb90e3.bundle` (full) and `innodata-taskforge-devfactory-b0f0d55.bundle` (fdb90e3..b0f0d55) in this session's container.

## 1. Status of every requested feature

Statuses: **COMPLETED AND TESTED** · **IMPLEMENTED BUT NOT TESTED** · **PARTIALLY IMPLEMENTED** · **BLOCKED BY EXTERNAL CONFIGURATION** · **PLANNED**.

| # | Feature | Status | Evidence / what remains |
|---|---|---|---|
| 1 | DEVFACTORY branding (landing, app, health, API title) | COMPLETED AND TESTED | `test_health_and_index`, browser test |
| 2 | Accounts, sessions, CSRF, password change/reset, rate limits | COMPLETED AND TESTED | `test_saas_accounts.py` (26 test functions, some parametrised) |
| 3 | Workspaces, members, roles (owner/admin/member/viewer), audit log | COMPLETED AND TESTED | isolation and role tests; Settings → Workspace |
| 4 | Team invitations by e-mail | PLANNED | members must sign up first, then an admin adds them |
| 5 | Database, Alembic migrations, SQLite + PostgreSQL | COMPLETED AND TESTED | suite passes on both; migration 0002 tested on populated data |
| 6 | GitHub App: install, link (verified via the user's GitHub access), status, permissions summary, sync, unlink, webhook | IMPLEMENTED AND TESTED against a simulated GitHub API; **BLOCKED BY EXTERNAL CONFIGURATION** for a real run | needs a GitHub App (DEPLOYMENT.md §7); the GitHub REST API was unreachable from this session |
| 7 | Read-only vs development connection | COMPLETED AND TESTED | derived from the permissions GitHub granted (`permission_summary`) |
| 8 | Repository browser (search, owner/language/visibility filters, pagination) | COMPLETED AND TESTED (simulated GitHub) | Repositories page |
| 9 | Import by URL (public) | COMPLETED AND TESTED | including a real clone of a public GitHub repository (opt-in network test) |
| 10 | Private import through an installation | COMPLETED AND TESTED (simulated GitHub) | real run needs the App |
| 11 | Branches, commit pinning, history, diff and compare | COMPLETED AND TESTED | `test_commit_compare`, browser test (History tab) |
| 12 | GitHub write operations (branch, push, PR, merge) | Push of the AI Engineer's branch and pull request creation: IMPLEMENTED AND TESTED (local remote, simulated GitHub API), behind `require_approval`; merge: PLANNED | a real run needs the GitHub App with contents and pull_requests write |
| 13 | Permission levels 1–5 and approval records (user, workspace, repo, action, branch, hash, scope, expiry; re-checked at execution; never the default branch; never above App permissions) | COMPLETED AND TESTED | `test_approval_gate`, `test_approval_respects_installed_permissions_and_roles` |
| 14 | Repository intelligence (facts with file:line vs heuristics) | COMPLETED AND TESTED | Overview/Dependencies/Tests/Risks tabs |
| 15 | Explorer, code search, symbol search | COMPLETED AND TESTED | API tests + browser test |
| 16 | Task Manager (statuses backlog … cancelled, AC-n criteria, related files checked against the index, comments, activity) | COMPLETED AND TESTED | `test_dev_task_lifecycle_and_rules`, browser test |
| 17 | AI provider management with real connection test | IMPLEMENTED (Groq, Anthropic, Gemini via `google-genai`); **BLOCKED BY EXTERNAL CONFIGURATION** (no key) | OpenAI, OpenRouter: PLANNED. Gemini errors (quota, rate limit, bad key, unknown model, timeout) tested against a simulated endpoint |
| 18 | AI Engineer: repo-aware chat, analysis, feature discovery, planning, isolated implementation, sandboxed tests, advisory review, approvals | IMPLEMENTED AND TESTED with a simulated Gemini endpoint; **BLOCKED BY EXTERNAL CONFIGURATION** for real model output (needs a Gemini key) | `test_ai_engineer.py`, `test_gemini_provider.py`, `tests_frontend/ai_engineer_ui.js`; see AI_ENGINEER_PLAN.md §5 |
| 19 | Code review UI for AI changes | IMPLEMENTED AND TESTED in the AI Engineer session page (diff, static checks, server test runs, advisory review, approve/reject) | the separate "Coding Workspace" page is still PLANNED |
| 20 | Task Factory on pallets/click (spec, reference, tagged tests, quality gate, diversity, export) | COMPLETED AND TESTED (earlier validated submission) | registered into workspaces read-only |
| 21 | Task Factory for imported repositories (12–15 candidates, feasibility, novelty, fingerprinting) | PLANNED | needs an AI provider |
| 22 | Harbor validation | COMPLETED AND TESTED for the 5 Click tasks (NOP 0.0 / Oracle 1.0, run `20261205T142757Z`) | Validation Center shows recorded runs |
| 23 | TaskProof (traceability, wrong-solution probes, mutation, blind solvers, triage, repair loop, certificates) | PLANNED | TaskProof page shows existing evidence and "not run" per gate; no task is called certified |
| 24 | Benchmark Center | PLANNED | shows no scores |
| 25 | Reports (jobs with logs and retry, audit, usage, exports link) | COMPLETED AND TESTED | browser test |
| 26 | Billing / paid plans | PLANNED (not implemented, stated in the UI) | |
| 27 | Deployment (Dockerfile, compose web + worker + Postgres, `.env.example`, backups) | PARTIALLY IMPLEMENTED | compose verified in production mode; the `apt-get install git` layer could not be built here (network policy); no public host |
| 28 | Windows PowerShell support | IMPLEMENTED BUT NOT TESTED | no Windows machine available |

## 2. Test results (this session, actual runs)

| Suite | Result |
|---|---|
| `pytest tests_pipeline` on SQLite (after the AI Engineer) | 145 passed, 1 skipped (Harbor-dependent); the AI Engineer workflow test ran real Docker sandboxes |
| `pytest tests_pipeline` on PostgreSQL 16 (`TASKFORGE_TEST_DATABASE_URL`) | 145 passed, 1 skipped |
| `tests_frontend/ai_engineer_ui.js` against `tests_frontend/ai_engineer_server.py` (simulated Gemini, everything else real) | 19 checks, 0 failures; server test run shown as passed |
| `tests_frontend/devfactory_smoke.js` (landing, sign-up, factory registration, `file://` repo import and all repo tabs, dev task, 21 routes × desktop/tablet/phone, sign-out) | 82 checks, 0 failures; no console errors or CSP violations |
| `tests_frontend/smoke.js` (legacy dashboard at `/factory`) | 32 checks, 0 failures |
| `ruff --select E9,F` | clean on changed code (2 unused imports remain in untouched pipeline files) |
| Container: `docker compose up` web + worker, production mode | healthy; migrations; CSRF; strict CSP; worker processes jobs |

## 3. Bugs found and fixed during this phase

- Job progress never updated in the UI (`watchJob` checked `isConnected` before the element was mounted).
- Signed-out page loads logged a 401 console error → `GET /api/v1/auth/session`.
- Worker could start before the web service migrated the database → `depends_on: service_healthy`.
- PostgreSQL test runs were order-dependent (persisting content-addressed analyses) → schema reset per test run.
- TaskProof was labelled "partial" in the navigation although no gate exists → "planned".

## 4. What you need to do (external actions)

1. **Approve a push** of `claude/devfactory-platform-20261206` (nothing has been pushed; no PR created).
2. **GitHub App**: create it with the URLs and permissions in DEPLOYMENT.md §7, store the private key outside the repository, and set the six `GITHUB_APP_*` variables. Read-only permissions are enough until write operations are built.
3. **AI provider key** (Groq or Anthropic): add it in Settings → AI providers and run the connection test. AI chat/agents still need to be built after that.
4. **Hosting**: a Linux VM with Docker (DEPLOYMENT.md §2); set `TASKFORGE_SECRET_KEY`, `TASKFORGE_API_TOKEN`, `TASKFORGE_PUBLIC_URL`; run `docker compose up -d --build`; confirm `/api/health` shows `"git_available": true`.
5. **Windows**: run `scripts\setup.ps1`, `scripts\start.ps1`, `scripts\test.ps1` once and report the output.
6. **Challenge guide**: the official Track 1 guide is not in the repository; please add or link it so the remaining TaskProof work can be checked against it.

## 5. Recommended next steps (in order)

1. TaskProof gate 1 — deterministic criterion-to-test traceability for the five Click tasks (no AI needed), with JSON/Markdown certificates listing only gates actually run.
2. TaskProof gate 2 — wrong-solution clause variants and mutation testing run in Harbor containers.
3. AI chat with repository tools and citations (after a key is configured), then the agents.
4. GitHub write operations behind `require_approval()` (branch → push → PR), after a real App is configured and you approve write access.
5. E-mail invitations; shared rate limiter for multi-process deployments.

## 6. Preservation

The TaskForge pipeline, the five validated task packages, `validation/runs/`, `submission/` and `submission.zip`, and the Click baseline are unchanged since `8aa5e32` (the only pipeline change, `taskforge/llm.py`, adds per-workspace keys and was made in `fdb90e3`). The legacy dashboard still works at `/factory`.
