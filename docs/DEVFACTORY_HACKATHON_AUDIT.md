# DEVFACTORY — Hackathon audit (Track 1: Coding Task Factory)

Audited on 2026-12-06 at commit `b979a75` (branch `claude/devfactory-platform-20261206`, checkpoint tag
`backup/pre-hackathon-upgrade-b979a75`). The audit was done in the cloud development container against this
repository. Your Windows checkout and its running Docker Compose stack were not reachable from here, so the
"running configuration" findings come from `docker-compose.yml`, the Dockerfile and test runs in this container.

Status keys: **Working** (verified by a test or a run) · **Partially working** · **Broken** · **Missing** ·
**Planned** (shown in the UI as planned, not built) · **Needs external credentials**.

## 1. What Track 1 asks for, and where the project stands

| Requirement | Status | Evidence / gap |
|---|---|---|
| Pipeline that takes a real repository and creates tasks | **Partially working** | `taskforge/` pipeline (analyse → discover → build → quality → diversity → Harbor validate → export) works for **pallets/click only**. Task specs, reference patches and tests in `task_sources/` were authored once and are rebuilt and validated by the pipeline; nothing generates new tasks for an imported repository. |
| Clear, achievable requirements | **Working** (Click) / **Missing** (imported repos) | 6 Click task specs with acceptance criteria; none for imported repositories |
| Reference implementation in the repo's stack | **Working** (Click) / **Missing** (imported repos) | `reference.patch` per Click task, checked by `taskforge/reference.py` |
| Feature tests + regression tests | **Working** (Click) / **Missing** (imported repos) | fail_to_pass / pass_to_pass classified in Docker (`testgen.classify`) |
| Starting repository version recorded | **Working** | baseline commit `cf19179…` in every package (`BASELINE.json`, `task.toml`) |
| Reliable validation evidence | **Working** (Click) | Harbor NOP 0.0 / Oracle 1.0 recorded runs (`validation/runs/…`, `output/validation_report.json`) |
| Wrong-solution checks | **Partially working** | `taskforge/probes.py` exists for Click; TaskProof page says "not run" for imported repos |
| Meaningful variation / near-duplicate checks | **Working** (Click) | `taskforge/diversity.py` + `similarity.py` pairwise report; not applied to imported repos |
| Usable, exportable task packages | **Working** (Click) | `harbor-tasks/<slug>/` Harbor format; `submission.zip`; no per-task export from the web app |

**Main gap:** the web product cannot generate a new task for any repository other than the built-in Click
example. The AI Engineer (Gemini, isolated clone, Docker sandbox) has most of the machinery needed, but it
produces a development change, not a validated task package.

## 2. Product, UI and access

| Area | Status | Finding |
|---|---|---|
| Landing page `/` | **Partially working** | Marketing layout with a Pricing section, Free/Team plans, "Sign in" and "Create account" buttons, and a TaskProof section for a feature that is not built |
| Sign-up / sign-in gate | **Working**, but blocks the demo | `/app` requires an account; judges must register first |
| Settings → Plan tab | **Working** but off-topic | Shows plan limits; billing does not exist |
| Navigation | **Partially working** | 15 entries, including placeholder pages: Coding Workspace (planned), Pull Requests (planned), TaskProof (planned), Benchmark Center (planned); "Task Factory" points users to the legacy `/factory` dashboard to run the pipeline |
| Dashboard | **Working** | Counts come from the database; mixes development-task and factory metrics |
| Repositories: import public URL, clone, index, explorer, search, symbols, history, compare | **Working** | API + browser tests; real public clone tested |
| Private repositories via GitHub App | **Needs external credentials** | Tested against a simulated GitHub API only |
| Task Manager (development tasks) | **Working** | Not part of the Track 1 flow |
| Task Factory page | **Partially working** | Lists registered Click tasks read-only; cannot generate or validate from the app |
| Validation Center | **Partially working** | Shows recorded Harbor runs; cannot start a validation |
| TaskProof page | **Planned** | Every gate shows "not run" |
| Benchmark Center | **Planned** | No results (correctly) |
| Reports: jobs, audit, usage, exports | **Working** | Exports link is for the legacy factory output |
| AI Workspace page | **Partially working** | Status page only; the chat lives in the AI Engineer |
| AI Engineer (AI Agents) | **Working** with a simulated Gemini endpoint; **Needs external credentials** for real output | `test_ai_engineer.py`, browser test |
| Legacy factory dashboard `/factory` | **Working** | Runs the Click pipeline stages; needs Harbor + Docker on the host for validation |

## 3. Backend, data and execution

| Area | Status | Finding |
|---|---|---|
| Database + Alembic (SQLite / PostgreSQL) | **Working** | 145 tests pass on both |
| `coding_tasks`, `validation_runs`, `validation_results` tables | **Working** | Used only by the read-only Click import (`factory_import.py`); can hold generated tasks without a schema change |
| Job queue + worker | **Working** | Atomic claim, retries, cancellation |
| Docker test sandbox (`sandbox.py`) | **Partially working** | Works when the worker runs on a Docker host. It uses **bind mounts**, which point at the wrong paths when the worker itself runs in a container (Docker Compose, Docker Desktop on Windows), and the compose worker has no Docker access at all, so tests are "not run" under Compose |
| Harbor validation | **Working** on a host with Harbor + Docker | Harbor 0.25 is installed in this container (`hvenv`), not in the Docker image |
| Gemini provider | **Working** (simulated endpoint); **Needs external credentials** | No key was available here |
| Secrets | **Working** | Keys encrypted, redacted, never returned; `.env` git-ignored |

## 4. Docker Compose

| Item | Status | Finding |
|---|---|---|
| `web` + `worker` (+ optional Postgres) | **Working** in production mode (verified earlier in this container) | Web published on `127.0.0.1:8000` only |
| Test sandbox under Compose | **Broken for the AI features** | No Docker socket and no Docker CLI in the image → generated tasks and AI changes cannot be validated under Compose |
| Image build (`apt-get install git`) | **Not verified here** | The build container's network policy blocked apt; works on a normal machine |

## 5. Broken or misleading items found

1. Landing page advertises Pricing, plans and TaskProof (not built) — remove.
2. Sign-in / Create account block the judge demo — add a local-only demo mode (backend security unchanged).
3. Navigation exposes four placeholder pages — remove from navigation; keep honest statements where relevant.
4. "Task Factory" cannot generate tasks for imported repositories — **build it** (the core Track 1 gap).
5. Validation Center cannot run validation — **build it** for generated tasks; keep recorded Harbor runs for Click.
6. Sandbox bind mounts break inside containers — switch to streaming the files in and out (no bind mounts).
7. No per-task package export or JSON/Markdown evidence report in the web app — **build it**.

## 6. Implementation plan (this upgrade)

1. Sandbox without bind mounts (tar streamed over stdin/stdout), per-test results, vendored pytest wheels so
   installs work offline; opt-in Compose override that gives the worker Docker access for local demos.
2. Task generation for imported Python/pytest repositories, reusing the AI Engineer's analysis, discovery and
   tool loop: Gemini writes the reference implementation and a separate feature-test file plus a structured
   specification with acceptance-criterion → test mapping. The server then validates deterministically:
   baseline suite, feature tests fail on the starting commit (NOP), pass with the reference (Oracle),
   no regressions, partial-solution probes rejected, criteria mapped to tests, near-duplicate check.
   Results are stored in the existing `coding_tasks` / `validation_runs` / `validation_results` tables.
3. Harbor-format package per generated task (`task.toml`, `instruction.md`, `environment/Dockerfile`,
   `tests/test.sh`, `tests/test_outputs.py`, `solution/solve.sh`, `README.md`) plus evidence files;
   downloads as `.zip`, JSON and Markdown.
4. UI: landing page without SaaS elements; navigation Overview · Repositories · Generate Tasks · Task Library ·
   Validation · Evidence & Exports · AI Engineer · Settings; consistent type scale.
5. Local-only demo mode.
6. Tests (API, sandbox, generation with a simulated Gemini endpoint, browser), docs, Compose verification.

Limits stated up front: generation needs a Gemini key (without one the UI says so); Python/pytest repositories
only; Compose validation needs the opt-in Docker access.

## 7. Results after the upgrade (2026-12-06, verified in the Linux development container)

Status keys: **WORKING** (verified by a test or a run here) · **PARTIALLY WORKING** · **BLOCKED** · **NOT IMPLEMENTED** · **NOT VERIFIED**.

| Item | Status | Evidence |
|---|---|---|
| Landing page: title, subtitle, *Open Workspace*, *Try Sample Repository*, workflow, real screenshot; no pricing, sign-in buttons, testimonials or placeholder cards; light and dark themes | **WORKING** | `tests_frontend/factory_ui.js` (checks text, absence of SaaS elements, CSP errors, overflow). The screenshot comes from that browser test, where Gemini's replies are simulated and the validation runs are real; the caption says so |
| Navigation: Overview · Repositories · Generate Tasks · Task Library · Validation · Evidence & Exports · AI Engineer · Settings | **WORKING** | browser tests check the order; old placeholder pages are no longer in the navigation; old links (`#/dashboard`, `#/factory`) redirect |
| Local demo mode (no registration, localhost only, backend checks unchanged) | **WORKING** | `test_demo_mode.py` (9 tests: off by default, refused in production without the extra switch, for non-local clients, proxy headers, foreign hosts and origins, without the header); via Docker Compose: 200 on localhost, 403 for a proxied or foreign-host request |
| Overview with real counts and readiness (sandbox and Gemini, with reasons) | **WORKING** | `routes_factory.py` overview, `test_task_factory.py`, browser test |
| Repository import with progress and errors | **WORKING** | existing tests plus the browser test; real public clone tested earlier |
| Generate Tasks: 11-step workflow | **WORKING** (Python/pytest) with a simulated Gemini endpoint; **NOT VERIFIED** with real Gemini | `test_task_factory.py` (generation, rejection, repair, package, export, re-validation); browser test generates 3 tasks, one of which needs a repair round |
| Test environment / baseline in the sandbox (no Gemini needed) | **WORKING** | pallets/click sample at `cf19179e`: 2410 passed, 24 failed (pager tests need `less`), 22.6 s; the 2410 matches the Click pipeline's recorded pass_to_pass count |
| Task spec fields (title, problem, repository, commit, requirements, criteria → tests, files, constraints, expected behaviour, interface, reference, feature and regression tests, difficulty, tags, status) | **WORKING** | task detail page and `export.json` |
| Validation gates: static, NOP, Oracle, regression, repeat run, wrong-solution probes, duplicate check | **WORKING** | per-gate evidence; rejected attempts recorded as runs |
| Re-validation from stored sources | **WORKING** | API test and browser test |
| Harbor package (`task.toml`, `instruction.md`, `environment/Dockerfile`, `tests/test.sh`, `tests/test_outputs.py`, `solution/solve.sh`, `README.md`, evidence) | **WORKING** | test builds the package's image and checks NOP reward 0 / Oracle reward 1; **real Harbor 0.25.0 on a generated package: lint passes, NOP 0.0, Oracle 1.0** (this run found two `task.toml` problems, both fixed: `network_mode`, separate verifier) |
| JSON / Markdown / zip exports, per task and per workspace | **WORKING** | API and browser tests |
| Task Library search and filters | **WORKING** | browser test |
| Built-in Click tasks and recorded Harbor runs | **WORKING** (read-only registration) | unchanged |
| AI Engineer (secondary) | **WORKING** with a simulated Gemini endpoint | `ai_engineer_ui.js` 19/19, API tests |
| Gemini rules: key server-side, errors surfaced, no silent model switch, no fake output, AI cannot approve its own task | **WORKING** (by design and tests) / **NOT VERIFIED** against the real API | no key was available here |
| Docker Compose: image with Docker CLI, opt-in `docker-compose.sandbox.yml` (socket in the worker only), worker-reported sandbox status | **WORKING** in the Linux container | stack healthy; worker (uid 10001 + socket group) ran a real sandbox baseline; web showed the worker's status. The image was built from a copy whose apt step was replaced, because this container's network policy blocks Debian mirrors |
| Docker Compose on Docker Desktop for Windows | **NOT VERIFIED** | no Windows machine was reachable; troubleshooting in INSTALLATION_GUIDE.md |
| Private repositories (GitHub App) | **PARTIALLY WORKING** | tested against a simulated GitHub API only |
| Other languages, Benchmark Center, billing | **NOT IMPLEMENTED** | stated in the UI and docs |

Test totals (this container): backend **163 passed, 1 skipped** on SQLite and on PostgreSQL; browser: judge path 50/50, AI Engineer 19/19, app smoke 73/73 (with a `file://` repository), legacy dashboard 32/32; `ruff` (E9, F) clean.

Fixed during verification: the repair prompt did not name the task being repaired; rejected attempts were not stored as validation runs; the landing page used inline styles blocked by the CSP; `task.toml` used values Harbor rejects; the sandbox did not provide the project's package metadata, and one collection error aborted the whole baseline (both made the pallets/click sample unusable); test runs ordered by second could swap.
