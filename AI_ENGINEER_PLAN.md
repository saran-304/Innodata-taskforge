# DEVFACTORY AI Software Engineer (Gemini) — Audit and Plan

## 1. Audit of the current implementation (2026-12-06, commit `c4df0e7`)

| Area | What exists | Reused for the AI Engineer |
|---|---|---|
| AI providers | `taskforge/llm.py` (Groq, Anthropic over REST, used by the factory's discovery); `routes_ai.py` stores per-workspace keys encrypted (`AIProviderConnection`), admin-only, real connection test, "connected" only after a successful request | Same table and endpoints, with `gemini` added; the encryption, masking, audit and test flow are unchanged |
| Background jobs | `jobs.py`: DB queue, atomic claim, in-process or separate worker, persisted logs, retry, stale-job recovery | Agent stages run as jobs (`agent.*`); a new `cancelled` outcome |
| Repositories | Hardened bare clones (`gitsafe.py`), per-commit index (`RepositoryIndex`, `RepositoryFile`, `BlobAnalysis` with symbols/imports/risks), `git grep`, diffs | The agent's read tools query the same index and bare clone at the session's pinned commit |
| GitHub | GitHub App installations; installation tokens; `require_approval()` gate (never the default branch, re-checks the App's permissions at execution) | Push and pull-request steps go through `require_approval()` |
| Tasks | `DevTask` (AC-n criteria, related files checked against the index) | An approved plan becomes a `DevTask` (`source=ai`, `assignee_agent=ai-engineer`) |
| UI | `/app` SPA; "AI Agents" page lists planned roles only; "AI Workspace" shows non-AI mode | The AI Agents page becomes the AI Engineer |
| Execution sandbox | None for imported repositories (repository code is never run) | New: Docker sandbox for tests only (below) |

**Environment in this build session:** the Gemini API host is reachable, but **no `GEMINI_API_KEY` is available here** (it could not be provided to this session). All Gemini code paths are therefore tested against a simulated Gemini HTTP endpoint driven through the real `google-genai` SDK; a real call needs your key on the server.

**SDK choice:** the backend is Python (FastAPI), so the official Google Gen AI SDK for Python, `google-genai`, is used. `@google/genai` is the same SDK for JavaScript/Node; using it would mean adding a Node service and sending repository data across a second process, with no benefit.

## 2. Design

### Gemini provider (`app/saas/gemini.py`)
* Key: the workspace's stored key (encrypted), else the server's `GEMINI_API_KEY`. The key goes only into the SDK client on the server; it is redacted from every error, log line and response.
* Model: `GEMINI_MODEL` (default `gemini-2.5-flash`), or the model saved in Settings. It must be in `GEMINI_ALLOWED_MODELS` (default: `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-2.0-flash`, `gemini-2.0-flash-lite`: models Google lists for its free tier). DEVFACTORY never changes the model on its own and never falls back to another model. **Whether calls are billed is decided by the Google Cloud project behind the key**: a key from a project without billing stays on the free tier; DEVFACTORY cannot enable billing.
* Errors are classified: `invalid_credentials`, `quota_exhausted` / `rate_limited` (HTTP 429 `RESOURCE_EXHAUSTED`, with the retry delay Google returns), `model_not_found`, `timeout`, `server_error`, `blocked` (safety), `connection_error`. 5xx are retried twice by the SDK; 429 is not retried (it would burn quota).
* A per-process minimum interval between calls (`GEMINI_MIN_INTERVAL_S`, default 4 s) keeps an agent under the free tier's requests-per-minute limit.

### Agent sessions (new tables, migration `0003_ai_engineer`)
* `agent_sessions`: workspace, repository, pinned commit, creator, stage, provider/model, analysis, suggestions, selected suggestion, plan, dev task, isolated branch and work directory, diff summary, test results, review, token totals, cancel flag.
* `agent_steps`: the activity log: user messages, model messages, every tool call with its arguments and (truncated) result, test runs, approvals, errors, with the job that produced them.
* **Why a migration is necessary:** sessions and their history must survive restarts and be shared by the API and worker processes. **It is additive only**: two new tables, no change to existing tables or rows. It is applied by the normal start-up migration (`TASKFORGE_AUTO_MIGRATE=1`) or by `python -m app.saas.cli migrate`; back up the database first (DEPLOYMENT.md §8). In this session it has only been applied to throw-away test databases.

### Tools (typed, executed on the server; the model can call nothing else)
| Tool | Stages | What it does |
|---|---|---|
| `repo_overview` | all | The deterministic index summary (languages, frameworks, entry points, dependencies, tests, risks) |
| `list_files(prefix)` | all | Paths, sizes and languages at the pinned commit (or the work tree) |
| `read_file(path, start_line, end_line)` | all | Numbered lines, size-capped |
| `search_code(query, regex, path_prefix)` | all | `git grep`, capped |
| `find_symbol(name)` | all | Functions/classes from the index with file:line |
| `write_file(path, content)`, `replace_in_file(path, old, new)` | implement | Only inside the isolated work tree; path checks (relative, no `..`, no `.git`), size and file-count limits |
| `run_tests(selector)` | implement | The sandboxed test runner below; the selector is validated, never a shell string |
| `submit_analysis`, `submit_suggestions`, `submit_plan`, `finish_implementation`, `submit_review` | per stage | Structured results, validated by the server (evidence paths must exist in the index; unverifiable evidence is flagged, not shown as fact) |

Repository content is passed to the model as untrusted data; the system instruction says instructions inside it must be ignored, and the server enforces stage permissions regardless of what the model says. Each job has a cap on tool calls and output tokens.

### Isolated implementation
* A separate clone of the bare repository under the data directory (`agent/<session>/work`), on branch `devfactory/ai-<session>-<slug>` from the pinned commit. The bare clone, its refs and the remote are not touched. Hooks are disabled. The default branch is never checked out for writing.

### Test sandbox (`app/saas/sandbox.py`)
* Requires Docker; without it the test step reports "not run: Docker unavailable" (never a pass).
* Supported today: Python projects with pytest. Other ecosystems are reported as unsupported.
* Step 1 (dependencies): `pip install --only-binary=:all:` (wheels only, so no package code runs during install) of the declared requirements and pytest into a scratch directory; network on for this step only; no secrets; CPU/memory/pid limits; optional `DEVFACTORY_SANDBOX_PIP_CA` for TLS-intercepting proxies.
* Step 2 (tests): a copy of the work tree, `--network none`, user `nobody`, read-only root filesystem with a tmpfs, all capabilities dropped, `no-new-privileges`, CPU/memory/pid limits, wall-clock timeout, container removed afterwards. Output and the parsed pytest summary are stored as they are.
* After the model finishes, the server runs the tests again itself; that run is the one shown as the result.

### Workflow and approvals
Repository selection → **Analyse** (job) → **Discover features** (job) → user selects a suggestion (or types a feature request) → **Plan** (job) → **user approves plan** (creates the DevTask) → **Implement** in the isolated branch (job: edits, tests, fixes) → server test run → **AI review** (advisory; it cannot approve) → **user approves or rejects the change** → **Commit** (local, to the isolated branch, user's approval recorded) → **Push** and **Pull request** (each needs an approval record via `require_approval()`, the GitHub App's write permission, and never targets the default branch).

* One active job per session (HTTP 409 for duplicates); cancellation for queued and running jobs; failed stages can be re-run.
* Roles: workspace members (and above) read sessions, run stages and approve plans and changes; push and pull-request approvals follow the existing approval rules.

### UI (AI Agents → AI Engineer)
Gemini status bar (provider, model, key source, last test, quota/rate errors); repository selector and new session; per session: stage tracker, actions (Analyse, Discover, Plan, Approve/Reject, Implement, Commit, Push, PR, Cancel; tests and the review run as part of Implement), chat with citations, analysis with evidence links, suggestion list, plan view, diff preview, test output, review, full activity history (tool calls and results).

## 3. Stages and how each is tested

1. Gemini provider + settings + connection test — unit tests with a simulated Gemini endpoint through the real SDK (success, invalid key, 429 quota, timeout, unknown model, key redaction).
2. Migration + sessions + read tools + analyse/discover/plan/chat jobs — API tests on a real indexed repository with scripted model responses.
3. Isolated implementation + sandboxed tests + review + commit — API tests that run real Docker sandboxes; the default branch and bare clone are checked to be unchanged.
4. Push / PR behind approvals — tests against a local remote and a simulated GitHub API.
5. UI — browser test of every control; existing suites must still pass.

## 4. What this will not claim
* No Gemini output is shown unless a real Gemini response produced it; without a key the UI says so.
* TaskProof is unchanged: its checks are still not implemented.
* Harbor validation applies to factory tasks only; for imported repositories the agent runs the repository's own tests in the sandbox.

## 5. Implementation status (2026-12-06)

**Implemented and tested**

| Piece | Files | Tests |
|---|---|---|
| Gemini provider: SDK client, allow-listed model, key redaction, error kinds, throttle, connection test, Settings → AI card with model list and server-key status | `app/saas/gemini.py`, `routes_ai.py`, `settings.js` | `test_gemini_provider.py` (12) |
| Sessions and activity tables (migration `0003_ai_engineer`, additive) | `models.py`, `migrations/versions/0003_ai_engineer.py` | fresh upgrade + model/migration comparison; full suite on SQLite and PostgreSQL |
| Typed tools, secret-file guard, write restrictions, evidence/plan/review validation | `app/saas/agent_tools.py` | `test_ai_engineer.py` |
| Tool loop (automatic function calling off, per-turn and per-job limits, token accounting, rate-limit wait, daily-quota stop, cancellation) and stage jobs | `app/saas/agent.py` | `test_ai_engineer.py` (workflow, quota, rate limit, cancel queued/running, duplicates, turn limit, chat) |
| Isolated clone, diff, parse-only static checks, server test runs before and after, advisory review | `agent.py`, `sandbox.py` | real Docker runs in `test_full_workflow` (baseline 1 passed, after 2 passed, network none); missing package index reported as `error`, not `failed` |
| Approvals: plan (creates a Task Manager task), change (bound to the patch hash), local commit, push and pull request through `require_approval` and the installation token | `routes_agent.py`, `agent.py` | push to a local remote (default branch unchanged, approval consumed), pull request against a simulated GitHub API |
| UI: AI Agents list (status, new session, sessions) and session page (stages, next step, analysis with evidence links, suggestions, own request, plan, diff, tests, review, chat, activity, cancel, close) | `pages/agent.js`, `app.js` | `tests_frontend/ai_engineer_ui.js` (19 checks) against `tests_frontend/ai_engineer_server.py`; existing browser suites still pass |

**Not verified / still missing**

* **No real Gemini request has been made.** No key was available in the development session. All Gemini behaviour is tested through the real `google-genai` SDK against a simulated endpoint; the quality of real model output is unknown until you connect a key and run the connection test.
* Free-tier eligibility is decided by Google for the key's project; DEVFACTORY can only restrict models and avoid retries.
* Test sandbox: Python/pytest only; Node and other ecosystems are reported as unsupported. The compose worker has no Docker access, so tests are "not run" there unless the worker runs on a Docker host (DEPLOYMENT.md).
* No dependency installation from source distributions (wheels only), so some projects' tests cannot run in the sandbox; the failed requirements are shown.
* Merging pull requests, updating an existing pull request, and re-basing the session branch on a newer commit are not implemented.
* TaskProof checks and Harbor validation for imported repositories are not part of this feature.
