# Project Audit — TaskForge AI (web application and delivery)

| | |
|---|---|
| **Audited source** | branch `claude/audit-and-complete-taskforge`, commit `02276ac`, parent `768ea48` (original `main`) |
| **Date** | 2026-12-05 |
| **Backup** | `/home/user/backup/innodata-taskforge-02276ac-*.tar.gz` (full tree without the throw-away Click clone) and git tag `backup/pre-web-repair-02276ac` |
| **Earlier audit** | [AUDIT_REPORT.md](AUDIT_REPORT.md) covers the pre-audit state (`768ea48`). This document covers the state after that work. |

Every finding below was checked by running code, reading the file, or taking a screenshot in this session. Unverified suspicions are marked as such.

## 1. Inventory

| Area | Finding |
|---|---|
| **Frontend** | One static page, `click-task-factory/frontend/index.html`: vanilla JS with hash routing and 10 pages. No framework and no build step. The backend serves it at `/`. |
| **Backend** | FastAPI app, `click-task-factory/backend/app/main.py`, run with uvicorn. It offers 14 TaskForge routes plus 6 routes kept from before the audit (`/api/repository/*`, `/api/features/discover`, `/api/ai/*`). |
| **Storage** | No database. Every result is a JSON or JSONL file:<br>• pipeline outputs in `output/`<br>• Harbor evidence in `validation/runs/<run>/`<br>• pre-audit evidence in `validation/` and `evidence/`<br>Those files survive a restart. Job records do not (see B2). |
| **Authentication / authorization** | None. Any client that can reach the port can start pipeline stages, which run Docker and Harbor. uvicorn binds to `127.0.0.1` by default, and that is the only protection. |
| **AI providers** | Two separate integrations:<br>1. Pre-audit `backend/app/ai_provider.py`: Gemini, then Groq, through the vendor SDKs listed in `requirements-legacy-ai.txt`. It is used only by the legacy `task_generator.py`, which the app does not import.<br>2. `taskforge/llm.py`: Anthropic or Groq through the standard library. It is used by the Discover stage only when `TASKFORGE_LLM_PROVIDER` and a key are set.<br>Neither was ever called with a real key in this environment. There is no connection test and no status endpoint. |
| **Pipeline** | `taskforge/` modules A–I, run with `python -m taskforge analyze \| discover \| build \| diversity \| validate \| export \| all \| status`. |
| **Harbor** | `taskforge/harbor.py` calls `harbor lint` and `harbor run` (0.25.0) and parses `result.json`, `reward.txt` and `grading.json`. |
| **Docker** | Each task image is built offline from `environment/Dockerfile` on the pinned `python:3.12-slim` digest. Classification runs with `--network none`. There is no Dockerfile for the web app itself. |
| **Tests** | `tests_pipeline/`: 24 unit tests and 6 API tests; all 30 pass. There are no frontend tests, no auth tests (there is no auth) and no export test. The `backend/app/test_*.py` files are pre-audit manual scripts, not pytest tests. |
| **Validation evidence** | Run `20261205-final`: 5 of 5 tasks pass lint, score NOP 0.0 and Oracle 1.0. I re-checked this from the raw files: `result.json`, `reward.txt`, `grading.json` and the JUnit XML. Pre-audit evidence is untouched. |
| **Dashboard** | The 10 pages render with no console errors at 1400 px. |
| **Export** | `taskforge/export.py` writes `submission/`, `MANIFEST.json` with SHA-256 per file, and runs a credential scan. It does not produce a ZIP. |
| **Deployment** | None: no web-app Dockerfile, no Compose file, no hosting config, no `.env.example` and no deployment documentation. |

## 2. Working features (verified)

- **Baseline handling:** `cf19179e…` is verified from git objects. Task images carry the baseline as a `git archive` tarball, with blob hashes checked.
- **Discovery:** 18 candidates — 9 accepted, 6 merged, 2 rejected by probes executed against the baseline, 1 `needs_probe`.
- **Packaging, classification, quality gate and diversity:** 6 packages built; 5 accepted and 1 rejected (`click-custom-help-sections`, for executed reasons). The most similar selected pair has a mean similarity of 0.133, below the 0.35 threshold.
- **Harbor validation:** 5 of 5 tasks valid. Lint passes; NOP rewards are 0.0 and Oracle rewards 1.0.
- **Regression suite:**
  - 2410 pass_to_pass tests pass in every NOP and Oracle trial.
  - 24 `echo_via_pager` tests fail on the untouched baseline (the image has no `less`). They are excluded and reported, not counted as passes.
- **Export:** manifest and credential scan work.
- **Dependency audit:** `pip-audit -r requirements.txt` reports "No known vulnerabilities found".

## 3. Broken or missing (verified) — with priority and fix

| ID | Priority | Problem | Evidence | Fix |
|---|---|---|---|---|
| S1 | **P0 security** | No authentication on the mutating endpoints. `POST /api/actions/{stage}` starts Docker and Harbor work for any caller. | `main.py` has no dependency or check. | Add a bearer token from `TASKFORGE_API_TOKEN`. When it is unset, mutating endpoints accept only loopback clients. Production mode refuses to start without a token. |
| S2 | P1 security | No input validation on path parameters (`slug`, `job_id`); they are only checked for existence. | Code reading. Traversal is currently blocked only because `/` cannot appear in a path segment. | Validate against a regex and an allow-list. |
| S3 | P1 security | No security headers and no CORS policy. Same-origin is the default, which is safe, but it is not stated anywhere. | Code reading. | Add headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and a CSP. Document that CORS is closed. |
| B1 | P1 | Partial validation (`validate --only X`) replaces `validation_report.json` with a report covering only X. The dashboard then hides the other tasks' validated results, and `all_valid` refers only to the subset. | `pipeline.stage_validate`. | Merge per task, recording a `run_id` for each task. Compute `all_valid` over the selected tasks. |
| B2 | P1 | Job records (dashboard actions) live in memory and are lost on restart. The Overview has no "recent runs" list or pipeline status for stages started from the UI. | `JOBS` dict in `main.py`; `output/pipeline_run.json` does not exist. | Persist jobs to `output/jobs.jsonl`. Mark jobs that were running at a restart as `interrupted`. Show recent jobs. |
| B3 | P2 | Legacy history assigns every non-async evidence folder to `click-manpage-generation`. Today `evidence/retry-*` holds only logs, so no row is mislabelled yet, but a new folder would be. | `reports.legacy_history`. | Derive the task from the folder name. |
| B4 | P2 | Only the CLI's `taskforge all` writes a pipeline record. It has never been run end to end, so there is no `pipeline_run.json`. | `output/` listing. | Run `taskforge all` for the final evidence. Show its stages and the job log. |
| F1 | **P1 UX** | The layout is broken on phones. At 390 px the document is 580–720 px wide, the nav fills the first screen and tables overflow the page. | Playwright iPhone 13 screenshot: `scrollWidth` 580 / 720. | Collapsible nav drawer and scrollable table wrappers. |
| F2 | P2 | No toasts or confirmations. Errors show only inside the log box. Action buttons give no feedback when the server refuses (409, 401). | Code reading. | Toasts and an auth-token field. |
| F3 | P2 | There is no candidate review or approval, no search or filter, no package or ZIP download, no evidence log viewer, no Docker or Harbor status, and no charts beyond one bar column and a heat map. | Code reading. | Add each with a real backend endpoint. |
| A1 | P1 | No AI provider status or connection test. Nothing tells the user whether live discovery is configured. Live discovery and stored-batch replay are distinguished only inside `feature_discovery.json` (`sources[]`). | Code reading. | Add `GET /api/ai/providers` (key presence only, never the key) and `POST /api/ai/providers/{p}/test`, which makes a real minimal request. Show a provider panel. |
| E1 | P2 | Export makes no ZIP and no per-file trace (task or run) beyond folder names. | `export.py`. | Write `submission.zip`. Give every manifest entry a `task` and `validation_run` where they apply. Add a download endpoint. |
| D1 | P1 | No deployment artefacts. | — | Web-app Dockerfile and Compose file, `.env.example`, `DEPLOYMENT.md` describing the split between the web host and a Harbor worker. |
| W1 | P1 | No Windows workflow: only `run_demo.sh`, a bash script. | — | `scripts/*.ps1` plus PowerShell steps in `INSTALLATION_GUIDE.md`. **This container has no PowerShell or Windows, so they can only be written here, not tested.** |
| T1 | P2 | No frontend test and no test for auth or export. | — | Add a Playwright smoke test (10 pages × 3 viewports, console errors, overflow) and pytest cases. |

## 4. Tasks (status at `02276ac`)

| Task | Status | Notes |
|---|---|---|
| manpage | valid | Oracle 1.0 in `20261205-final` and in pre-audit `manpage-oracle-clean-patch`. A BOM and one ruff warning are open; investigated in Phase 5. |
| async | valid | Oracle 1.0. The "Oracle 0.0" is pre-audit evidence (`evidence/async-oracle`), kept unchanged. The root cause is in AUDIT_REPORT §async. |
| retry | valid | |
| interactive choice prompt | valid | |
| option grouping | valid | |
| custom-help-sections | rejected | 1 feature test passes on the baseline and 7 fail with its own reference. Stays rejected unless it is genuinely fixed. |

## 5. Security review summary

| Topic | State |
|---|---|
| Credentials in the repository | None. A credential-pattern scan of the tracked files and the export is clean; `.env` is gitignored. Keys are read only from the environment. |
| Environment files | `.env` and `.env.*` are ignored; there is no `.env.example` yet. |
| Authentication / authorization | **Missing** (S1). |
| CORS | No middleware, so cross-origin browser calls are blocked (same-origin only). |
| File uploads | No upload endpoint exists. |
| Path traversal | `docs` uses an allow-list. `tasks/{slug}` requires `task_sources/<slug>/spec.json` to exist. The patch applier inside images refuses `..` and absolute paths (unit-tested). Strict validation is still to add (S2). |
| Command execution | Every subprocess call uses argument lists; no `shell=True` or `os.system`. Actions come from a fixed allow-list. |
| Docker execution | Task containers run without network during classification. Harbor runs use Harbor's own Compose. Starting them needs access to the Docker socket, so the web process must not be exposed without auth (S1). |
| SQL injection | Not applicable: there is no database. |
| Dependencies | `pip-audit` finds no known vulnerabilities in `requirements.txt`. |
| Exported files | The credential scan aborts the export if a match is found. `.venv`, `.env`, caches and `.work` are excluded. |

## 6. Plan (executed in the following phases)

1. **Phase 4:** S1–S3, B1–B4, A1, E1, F1–F3.
2. **Phase 5:** manpage BOM and ruff investigation; inspect all five packages.
3. **Phase 6:**
   - run `taskforge all`: a full rebuild and classification, and a new Harbor validation run of all five tasks;
   - compare regression results across the untouched baseline, NOP and Oracle;
   - run all test suites.
4. **Phases 7–10:** UI verification at three viewports, deployment artefacts, documents, `submission.zip`, a new branch.

## 7. Status after the repair (added at the end of the work)

The sections above are left as they were written at the start. This table records what became of each finding. The evidence is in [VALIDATION_REPORT.md](VALIDATION_REPORT.md).

| ID | Status | Resolution and evidence |
|---|---|---|
| S1 | Fixed | Bearer token (`TASKFORGE_API_TOKEN`, constant-time compare). Without a token, write endpoints accept loopback callers only. Production refuses to start without a token. Tests: `test_api_security.py`; container check: 401 without a token. |
| S2 | Fixed | `slug`, `job_id`, `run_id` and package file paths are validated with patterns plus an inside-the-directory check. Tests: `test_input_validation`, `test_package_file_traversal_is_blocked`. |
| S3 | Fixed | CSP, `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store` on the API. No CORS (same-origin), documented in DEPLOYMENT.md. In production, job logs no longer include tracebacks (server log only). |
| B1 | Fixed | A partial validation merges with the last report. Each task keeps its own `run_id`; `all_valid` is computed over the selected tasks. Test: `test_regression_merge.py`. |
| B2 | Fixed | Jobs are persisted to `output/jobs.json`. A job that was running when the server stopped becomes `interrupted` and can be retried. Overview lists recent jobs. Verified across a server restart and a container re-creation. |
| B3 | Fixed | Legacy evidence is mapped to a task by the folder's first token. |
| B4 | Fixed | The full pipeline ran end to end from the web application (job `ba14c4c97e`, validation run `20261205T142757Z`). |
| F1 | Fixed | Mobile drawer and scrollable table wrappers. Smoke test: 10 pages × 3 viewports, no overflow. |
| F2 | Fixed | Toasts for every action result (including 401, 409 and 503) and an access-token panel. |
| F3 | Fixed | Candidate review and approval, search and filter, package file browser and download, evidence log viewer, live Docker and Harbor status, regression table, analytics charts. |
| A1 | Fixed | `GET /api/ai/providers` (key presence only) and `POST /api/ai/providers/{groq,anthropic}/test` (one real request; errors redacted). Discovery modes `auto`, `stored` and `live`. **Live Groq was not tested successfully: no key was available.** |
| E1 | Fixed | `submission.zip` with `MANIFEST.json` v2 (per-file SHA-256, task and validation run), `SHA256SUMS.txt`, credential scan, download endpoint. Required files are checked: the export fails if one is missing. |
| D1 | Done locally | Dockerfile, `docker-compose.yml`, `.env.example`, `.dockerignore`, DEPLOYMENT.md. The image was built and checked locally (VALIDATION_REPORT §8). **Not deployed publicly.** |
| W1 | Written, not verified | `scripts/setup.ps1`, `start.ps1` and `test.ps1`, plus PowerShell steps. **They have not been run on Windows.** |
| T1 | Fixed | Playwright smoke test (`tests_frontend/smoke.js`) and API, security, export and regression tests: 52 passed. |

**Tasks:**
- The manpage BOM and the lint findings were fixed in the reference. The tests were not changed.
- The retry import order was fixed.
- All five tasks were validated again in `20261205T142757Z`: NOP 0.0 and Oracle 1.0, with no new regression failures against the untouched baseline.
- `click-custom-help-sections` remains rejected.
