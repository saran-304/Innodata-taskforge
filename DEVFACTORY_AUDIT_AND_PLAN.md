# DEVFACTORY: Phase 0 Audit and Implementation Plan

Date: 2026-12-06. Team VISION X, Innodata AI Hackathon 2026, Track 1 (Coding Task Factory).
This document supersedes `SAAS_AUDIT_AND_PLAN.md` (kept for history) as the plan of record.

DEVFACTORY is the user-facing name. Internal package names (`taskforge`, `click-task-factory`, `app.saas`) are kept, so the CLI, scripts, Harbor packages and import paths do not break.

## 0.1 Verified state (checked in this session, not assumed)

| Item | Value | How it was checked |
|---|---|---|
| Remote | `https://github.com/saran-304/innodata-taskforge` | `git remote -v` |
| Pushed branch | `claude/taskforge-web-repair-20261205` at `8aa5e32` | `git ls-remote origin` |
| Local branch | `claude/devfactory-platform-20261206` (new, local only, not pushed) | `git branch --show-current` |
| Local checkpoint commit | `fdb90e3`: platform foundation (accounts, workspaces, repository import and indexing) | `git log` |
| Uncommitted changes before the checkpoint | Only the platform layer described in 0.3; no change under `output/`, `validation/`, `harbor-tasks/`, `task_sources/` or `evidence/` | `git status`, `git diff --stat` |
| Backups | tags `backup/pre-web-repair-02276ac`, `backup/pre-saas-8aa5e32`, `backup/pre-devfactory-fdb90e3`; git bundles in `/home/user/backup/` (outside the repository) | `git tag -l`, `ls` |
| Windows copy `C:\Users\SARAN\Innodata-Hackathon\innodata-upload` | **Not inspectable.** No computer is attached to this cloud session | `list_computer_folders` returned no folder |
| Official challenge guide | **Not in the repository.** Requirements below come from your prompts and the existing Harbor packages. Organizer-specific rules (task count, layout, trial counts) must be confirmed from the guide | `git ls-files` search |

## 0.2 What works today (evidence-backed)

| Capability | Status | Evidence |
|---|---|---|
| Click task factory pipeline (`taskforge/`: analyze, discover, build, quality gate, diversity, Harbor validate, regression comparison, export) | Works | 5 tasks validated in Harbor 0.25.0, NOP 0.0 and Oracle 1.0, run `validation/runs/20261205T142757Z` |
| Harbor task packages `harbor-tasks/` (5 accepted, 1 quality-rejected) | Preserved, unchanged | `git diff 8aa5e32 -- harbor-tasks` is empty |
| Factory dashboard (10 pages) | Works; now served at `/factory` | Playwright smoke test (earlier session) |
| Legacy API `/api/*` (37 routes, bearer token or loopback for writes) | Works, contract unchanged | `tests_pipeline/test_api*.py` |
| Platform API `/api/v1/*` (checkpoint `fdb90e3`) | Works | 65 new tests; full suite 117 passed, 1 skipped, on SQLite and PostgreSQL 16 |
| Accounts, sessions, CSRF, password reset (no e-mail configured), rate limits | Works | `test_saas_accounts.py` |
| Workspaces with owner/admin/member roles, audit log, usage records, plan limits (no billing) | Works | same |
| Public repository import by URL (bare clone, no checkout, no execution) | Works, including a real clone of `octocat/Hello-World` | `test_saas_repositories.py`, opt-in network test |
| Commit pinning, incremental blob-keyed indexing, intelligence with file:line evidence, tree, file, search, symbols | Works | same |
| GitHub **OAuth App** connection (user token) | Implemented, tested only against a simulated GitHub | same (MockTransport) |
| AI provider credentials (Groq, Anthropic), encrypted, real connection test | Implemented; never run against a real provider (no key) | `test_saas_accounts.py` (mocked provider) |

## 0.3 What is incomplete or missing against the DEVFACTORY brief

| Area (brief section) | State | Plan |
|---|---|---|
| Branding (§1) | User-facing pages still say TaskForge | Phase 1: rename user-facing text only |
| SaaS frontend (§13, §23) | `frontend/site/` holds placeholders | Phase 1: build the application UI on the existing API |
| GitHub **App** (installations, installation tokens, repository selection, webhooks) (§3.1) | Missing; only an OAuth App flow exists | Phase 2: add the GitHub App flow; keep OAuth as the user-login half of it |
| Authorised repository browser with search and filters (§3.3) | Partial (OAuth `user/repos` list only) | Phase 2 |
| Commit diff and compare (§3.5) | Missing | Phase 3 (read-only `git diff` on the bare clone) |
| Development task manager (§6.3) | Missing; only factory benchmark tasks exist | Phase 5 (manual tasks first; AI creation needs a provider) |
| Approvals and permission levels (§7) | Missing | Phase 6; all remote write actions stay disabled until it exists |
| GitHub write operations (branch, commit, push, PR) (§3.6) | Missing | Phase 6; needs a GitHub App with write permission and your approval |
| AI chat, agents and tools (§5) | Missing | **Blocked**: no AI provider key in this environment |
| Isolated code modification, patches, test runs for imported repositories (§6.4, §6.5) | Missing (the factory has Docker/Harbor runners for Click only) | Phase 5, reusing the Docker runner |
| Generic task factory for any repository (§8, §9) | Click-specific | Phase 7; AI generation **blocked** without a provider |
| TaskProof (§10) | Missing (the factory has a quality gate, NOP and Oracle only) | Phase 8: criterion traceability and probes can be deterministic for the Click tasks; blind solvers need providers |
| Benchmark Center (§12) | Missing | Phase 9; needs agent credentials |
| Production deployment (§22) | Docker image and compose exist; nothing deployed | Phase 10; no hosting credentials available |

## 0.4 What must be preserved

`harbor-tasks/`, `task_sources/`, `validation/`, `evidence/`, `output/`, `submission/`, `submission.zip` and its SHA-256, the reference patches, the Click baseline in `click-test/` and `.work/`, `scripts/*.ps1` and `scripts/*.sh`, the `python -m taskforge ...` CLI, the `/api/*` contracts and the `/factory` dashboard.
The platform layer only **reads** factory files; factory import writes database rows that point at them.

## 0.5 External credentials and actions required (none available in this session)

| Needed for | What you provide | Where it goes |
|---|---|---|
| GitHub App (repository access, private repositories, organisations) | Create a GitHub App: App ID, slug, client ID, client secret, private key (`.pem`), webhook secret; callback `…/api/v1/github/app/callback`, setup URL `…/api/v1/github/app/setup`, webhook `…/api/v1/github/webhook` | `.env` (`GITHUB_APP_*`), key file outside the repository |
| AI chat, agents, task generation, blind solvers | At least one provider key (Groq or Anthropic are implemented) | Settings → AI providers (stored encrypted) |
| Password-reset e-mail | SMTP host and credentials | `.env` (`TASKFORGE_SMTP_*`) |
| Public deployment | A host with Docker for the worker, a domain with HTTPS, a PostgreSQL database | `DEPLOYMENT.md` |
| Writes to GitHub (branch, push, PR) | Your explicit approval, per action, in the app | Approval records (Phase 6) |

## 0.6 Implementation sequence

Order follows the brief (§21), skipping nothing silently. "Blocked" items get their configuration UI and a clearly labelled unavailable state, never a simulated result.

1. **Phase 1, foundation**: DEVFACTORY branding, application UI (auth, dashboard, navigation, repositories, explorer, factory and validation views, settings). Done on the checkpoint API.
2. **Phase 2, GitHub App**: installation flow, installation tokens (server-side, encrypted, expiry-aware), authorised repository browser with search/filter/pagination, webhook for revocation, private import through installation tokens. Testable here only against a simulated GitHub API.
3. **Phase 3, intelligence**: add commit diff and compare to the existing index.
4. **Phase 5 (first part), task manager**: development tasks with the brief's statuses, priorities, labels, criteria and activity history; manual creation.
5. **Phase 6 (foundation)**: approval records and permission levels, enforced before any GitHub write. Write operations themselves stay disabled until a GitHub App with write permission is configured.
6. **Phases 4, 7–9**: provider-dependent. Kept as labelled states until a key is configured; deterministic parts of TaskProof (criterion traceability for the 5 Click tasks) can be built without a key.
7. **Phase 10**: docs, compose (API + worker + PostgreSQL), security review, full test run.

Each step is committed locally; nothing is pushed or opened as a pull request without your approval.
