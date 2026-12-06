# TaskForge AI: SaaS Transformation, Phase 0 Audit and Plan

Date: 2026-12-05. Scope: turn the existing TaskForge factory into a multi-user developer SaaS, **extending** it, not replacing it.

## 0.1 Verified starting state

| Item | Verified value | How |
|---|---|---|
| Branch | `claude/taskforge-web-repair-20261205` | `git branch --show-current` in the cloud checkout |
| Commit | `8aa5e32` | `git log`; the same SHA is on GitHub (`git ls-remote`: `refs/heads/claude/taskforge-web-repair-20261205 8aa5e32…`) |
| Working tree | clean | `git status --short` was empty |
| `main` on GitHub | `768ea48` (unchanged) | `git ls-remote` |
| Your Windows copy (`C:\Users\SARAN\Innodata-Hackathon\innodata-upload`) | **not inspected** | No computer folder is shared with this cloud session, so it cannot be read. If that copy has commits beyond `8aa5e32`, tell me before merging this work |
| Checkpoint | tag `backup/pre-saas-8aa5e32` plus a full bundle outside the repository | Created before any change |

## 0.2 What exists today, and what is reused

| Component | State | Reuse in the SaaS |
|---|---|---|
| `taskforge/` factory: analyze, discover, build, quality gate, diversity, Harbor validate, regression comparison, export | Works. 5 tasks validated (NOP 0.0 / Oracle 1.0, run `20261205T142757Z`) | **Kept unchanged.** It becomes the first project in the SaaS ("Click benchmark"), imported into the database read-only |
| Harbor packages `harbor-tasks/`, evidence `validation/runs/*`, `evidence/`, `output/*` | Preserved | **Not modified.** The database stores references (paths, run IDs, rewards) and never copies or rewrites them |
| `taskforge/gitutil.py` (reads git objects without a checkout), AST inventory in `analyzer.py`, Docker and Harbor runners, `patchapply.py`, export with SHA-256 | Generic | Reused by the new repository indexer and later phases |
| `taskforge/analyzer.py` | **Click-specific** (`src/click/…` paths) | Kept for the Click project; a new generic indexer serves imported repositories |
| `taskforge/llm.py` (Groq and Anthropic adapters, connection test, error redaction) | Works; never tested live (no key) | Reused by the AI provider layer |
| FastAPI backend `backend/app/main.py` (774 lines, 37 routes) | Works; single shared bearer token or localhost; persisted job file | **Kept.** The routes stay at `/api/*`; the new SaaS API is added under `/api/v1/*` |
| Dashboard `frontend/index.html` (10 pages) | Works; responsive | **Kept** and served at `/factory`. The new SaaS app is served at `/` and `/app` |
| Database | **None.** JSON and JSONL files only | Add a relational database (below) |
| Users, sessions, workspaces, roles, audit log | **None** | Add |
| GitHub integration | **None.** The Click baseline is cloned with git | Add |
| Tests | 52 pytest tests, 32-check Playwright smoke test | Keep; extend |

## 0.3 Gaps against the brief, and constraints in this environment

| Area | Gap | Constraint found in this session |
|---|---|---|
| Accounts, workspaces, RBAC, audit, rate limits | Missing | none |
| Relational database and migrations | Missing | SQLite works locally; a `postgres:16-alpine` image is available for a Postgres check |
| GitHub OAuth and repository listing | Missing | **The GitHub REST API is blocked from this session** (the session proxy returns 403 for repositories not attached to the session). There are also no OAuth App credentials. The OAuth flow can only be tested against a simulated GitHub API, not real GitHub |
| Public repository import (URL) | Missing | `git` over HTTPS to public GitHub repositories **works**, so this can be built and tested for real |
| Repository intelligence (languages, dependencies, symbols, tests, architecture, risks, search) | Click-only analyzer | Can be built deterministically, with file:line citations |
| AI chat, AI task generation, AI code review, PR assistant | Missing | **No AI provider key is available.** Live AI features cannot be tested. They will be built behind the provider interface and shown as "not configured" until a key passes a real connection test |
| Generic task generation for arbitrary repositories (reference, tests, validation) | The factory is Click-specific (baseline, test suite, wheels) | Needs an LLM to author references and tests, and per-language Docker runners. Large; later phase |
| Benchmarking real coding agents | Missing | Needs provider keys and Harbor agent runs with those models |
| Billing | Missing | Planned tiers only; no fake payments |
| Public deployment | Not deployed | No hosting credentials |
| Windows | PowerShell scripts unverified | No Windows machine |

## 0.4 Architecture decisions (additive, not destructive)

1. **Backend:** keep FastAPI. Add the package `backend/app/saas/` with versioned routers under `/api/v1`. The existing `/api/*` factory API is unchanged. Its write gate also accepts a signed-in platform admin, with a CSRF check.
2. **Database:** SQLAlchemy 2 with Alembic migrations.
   - `DATABASE_URL` defaults to SQLite at `click-task-factory/data/taskforge.db` (git-ignored), so local development and Windows need no server.
   - Postgres is used in production.
   - Foreign keys, unique constraints, indexes and timestamps on every table.
   - Tenant isolation is enforced in every query through workspace membership. Postgres row-level security is planned, not implemented now.
3. **Authentication:**
   - Passwords hashed with `hashlib.scrypt` (standard library).
   - Server-side sessions: random token, only its SHA-256 stored, in an HttpOnly, SameSite=Lax, Secure-over-HTTPS cookie.
   - Double-submit CSRF token on every state-changing request.
   - Login and reset rate limits.
   - Password-reset tokens are hashed, single-use and expire after 30 minutes. Email delivery needs SMTP settings; without SMTP the reset flow says so instead of pretending.
4. **Secrets:** GitHub tokens and AI keys are encrypted at rest with Fernet, using a key derived from `TASKFORGE_SECRET_KEY`. Production requires that key. Secrets are never returned to the browser and never logged.
5. **Repository import and safety:**
   - `git clone --bare` into `data/repos/<id>.git`. There is **no checkout and no code execution**; files are read with `git ls-tree`, `git show` and `git grep`.
   - Hooks are disabled, submodules and the `file://` protocol are blocked, and only `https://github.com/<owner>/<repo>` URLs are accepted (SSRF guard).
   - Size and time limits.
6. **Indexing:**
   - Each commit is indexed from `git ls-tree -r -l`. Per-file analysis is keyed by **blob SHA**, so re-indexing a new commit only analyses changed blobs (incremental).
   - Python symbols come from the AST. JavaScript and TypeScript symbols come from pattern matching and are labelled heuristic.
   - Dependencies are read from `requirements*.txt`, `pyproject.toml`, `package.json`, `go.mod` and `Cargo.toml`.
   - Each finding records its file and line, so the UI can cite it.
7. **Background jobs:** a database-backed job table. Workers claim jobs atomically. The worker runs inside the API process by default, and as a separate process with `python -m app.saas.cli worker` for deployments.
8. **Frontend:** no build step (keeps Windows setup to Python only). A new ES-module single-page app with the same design tokens, a dark theme and a new light theme, and an honest planned or blocked state for every feature that is not implemented.
9. **AI:** reuse `taskforge/llm.py` behind a provider interface. Repository text is passed to models as delimited, untrusted data under a fixed system policy (prompt-injection guard). AI output is labelled as a hypothesis, separately from facts drawn from the source code.

## 0.5 Phased plan, and what this session delivers

| Phase | Content | This session |
|---|---|---|
| 1 Foundation | Database and migrations; auth; workspaces and roles; audit log; rate limits; job queue; read-only import of the Click factory into the database; dashboard counts from the database; settings | **Build and test** |
| 2 GitHub intelligence | OAuth connection (tested against a simulated GitHub API); public URL import; branch and commit pinning; incremental index; explorer; code search; dependency, test, architecture and risk reports with citations | **Build and test** (live OAuth untestable here) |
| 3 AI workspace | Repository chat with retrieval, tool timeline, AI discovery for imported repositories | Provider interface and UI states only; **blocked on a provider key** |
| 4 Task factory for any repository | AI-authored references and tests; per-language runners; quality gates | Planned. The Click factory keeps working unchanged |
| 5 Validation and benchmarking | Generic Docker runners with CPU, memory, network and time limits; mutation testing; model benchmarks | Planned. Harbor NOP and Oracle for the Click tasks keep working |
| 6 Productivity | AI review, test improvement, PR assistant (with approval before any push) | Planned |
| 7 Production | Security audit, Docker with worker and Postgres, documentation | Partly: compose with Postgres and a worker; SECURITY.md |

**Nothing in this plan deletes or rewrites existing packages, evidence or factory code.** No step needs a destructive migration: the database is new.
