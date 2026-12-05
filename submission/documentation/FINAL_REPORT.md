# TaskForge AI: Final Report

Innodata AI Hackathon, Problem Statement 1: an automated software-engineering benchmark factory.

| Item | Value |
|---|---|
| Repository | https://github.com/saran-304/Innodata-taskforge |
| Branch with this work | `claude/taskforge-web-repair-20261205` (from `claude/audit-and-complete-taskforge` at `02276ac`; the original `main` is at `768ea48`) |
| Target repository | pallets/click at baseline `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Click 8.5.1), not modified |
| Validated tasks | 5. Each passes `harbor lint` and scores **NOP 0.0 / Oracle 1.0**, with **no new regression failures** against the untouched baseline (run `20261205T142757Z`) |
| Public deployment | **None.** The container was built and checked locally only (§13, VALIDATION_REPORT §8) |

Every number in this report comes from a file in the repository; the file is named next to the number. VALIDATION_REPORT.md holds the full evidence.

---

## 1. Overview

TaskForge takes a real Python repository, here Click, and turns AI-proposed feature ideas into Harbor benchmark tasks. A task is accepted only if:
- an agent that does nothing (NOP) scores 0;
- the reference solution (Oracle) scores 1;
- the reference breaks none of the repository's own tests that pass on the untouched baseline.

A web application runs every stage of the factory and shows its real outputs: logs, packages, Harbor evidence, the regression comparison, analytics and the export.

## 2. Problem

Benchmarks for coding agents need many tasks, and each task has to be checked. Building them by hand is slow, and AI-generated ideas are often wrong in one of these ways:
- the feature already exists upstream;
- two ideas are near-duplicates;
- the tests don't detect the missing feature;
- the reference doesn't pass its own tests;
- the patch breaks the existing suite.

A factory has to catch each of these mechanically, and it must never report a task as valid that Harbor has not actually graded.

## 3. Solution

A pipeline of six stages, each runnable from the CLI (`python -m taskforge <stage>`) or the web application:

```
Analyze ─► Discover ─► Build (reference · package · classify · quality gate) ─► Diversity ─► Validate (Harbor) ─► Export
```

The gates that do the actual checking:
- **Rules executed against the baseline:** a candidate whose feature is already present is rejected, with the file and line as evidence.
- **Test classification in Docker:** with `--network none`, on the baseline and again after the reference. This fixes `fail_to_pass` and `pass_to_pass` from observed results.
- **A 14-check quality gate.**
- **Five-dimension diversity scoring.**
- **Harbor:** lint, NOP and Oracle.
- **A regression comparison:** untouched baseline vs NOP vs Oracle.

## 4. Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for details.

| Layer | Implementation |
|---|---|
| Factory | `click-task-factory/taskforge/`: analyzer, discovery, builder, testgen (classifier), quality, diversity, harbor, regression, reports, export. Plain Python with no framework |
| Task packages | Harbor 0.25 layout (`task.toml` schema 1.4): pinned `python:3.12-slim@sha256:5b5fe805…`, a `git archive` tarball of the baseline verified blob by blob, vendored wheels so that images build offline, separate verifier, grading from JUnit XML |
| Backend | FastAPI (`backend/app/main.py`, version 1.1.0): REST API, token auth, security headers, persisted job queue, Docker and Harbor pre-flight checks |
| Frontend | One file of HTML, CSS and vanilla JS (`frontend/index.html`) with no build step; 10 pages, responsive at desktop, tablet and phone sizes |
| Storage | JSON and JSONL files in `output/` and `validation/runs/`; there is no database |
| Deployment | `Dockerfile` (web tier, non-root, healthcheck), `docker-compose.yml` with named volumes, `.env.example`; [DEPLOYMENT.md](DEPLOYMENT.md) |

## 5. AI methodology and disclosure

| Component | Who or what produced it | Verified how |
|---|---|---|
| Feature ideas: `generated-tasks/discovery-batch.json` (5) and `discovery-batch-v2.json` (7) | **Groq `openai/gpt-oss-120b`**, before the audit (the model name is recorded in the batch files) | Every idea is re-checked against the baseline by executable rules (§6). AI output is never trusted as fact |
| Live AI discovery (Groq or Anthropic adapter, provider test endpoint) | Code by Claude Code | **No successful live call:** no API key was available in the build sessions. With no key, the provider test reports `missing_credentials`, and a `live`-mode discover job fails with `LLMNotConfigured` |
| Audit, pipeline code, quality gate, regression comparison, web application, deployment files, documentation | **Claude Code (Anthropic)**, cloud sessions on 2026-12-05 | 52 pytest tests, a 32-check browser smoke test, a local container check |
| References, tests and instructions for retry, choice prompt, async and option grouping | **Re-authored by Claude Code** on 2026-12-05, from the Groq ideas | Harbor NOP 0.0 / Oracle 1.0, regression comparison |
| Manpage task | Reference and tests from the 2026-12-03 package. The tests are unchanged; Claude Code cleaned up the reference for `ruff --no-fix` (BOM, import, line length) | Validated again: Harbor NOP 0.0 / Oracle 1.0 |
| Rewards and test results | **Harbor 0.25.0, Docker, pytest.** Nothing was computed by an AI | Raw `result.json`, `reward.txt` and `grading.json` were inspected for every trial |
| Manual validation | The reviewer has to perform it; no human reviewer took part in this session | See §Remaining actions |

The stored Groq batches are replayed, not regenerated. The dashboard and `feature_discovery.json` label them as `ai_batch` (stored) and `live_llm` (`not_configured`), so a replay is never presented as a live result.

## 6. Feature discovery

Source: `output/feature_discovery.json`, mode `auto`, with `live_llm_used: false`.

**Inputs:**
- 6 task sources;
- 5 + 7 candidates from the stored Groq batches.

**Result:** 18 candidates.

| Status | Count | Notes |
|---|---|---|
| accepted | 9 | 6 of these have task sources; 3 more ideas were accepted but not built: aliases, config loader, progress styles |
| merged | 6 | AI candidates that duplicate a task source (matched by normalized title or origin), for example "Built-in retry decorator for commands" → `click-retry-decorator` |
| rejected | 2 | **Already upstream**, shown by a rule run on the baseline: `envvar: str \| cabc.Sequence[str] \| None` at `src/click/core.py:2348`, and `def shell_complete(` at `src/click/types.py:224` |
| needs_probe | 1 | The i18n helpers idea has no executable novelty probe, so it is neither accepted nor rejected |

In the web application, reviewers can approve or reject candidates (stored in `output/candidate_reviews.json`), search and filter them, and see each candidate's evidence.

## 7. Workflow

1. **Analyze:** `repository_analysis.json`. The baseline is verified from git objects. 17 modules, 89 public functions, 59 public classes, 43 test files and 573 test functions.
2. **Discover:** see §6.
3. **Build**, for each task source:
   - apply the reference in a clean worktree;
   - run the syntax check and `ruff check --no-fix` with Click's configuration;
   - assemble the Harbor package;
   - classify the tests in Docker on the baseline and on the reference;
   - run the quality gate.
4. **Diversity:** see §9.
5. **Validate:**
   - `harbor lint`;
   - `harbor run -a nop` and `-a oracle`;
   - store the untouched-baseline evidence alongside;
   - run the regression comparison.
6. **Export:** `submission/` and `submission.zip` with a SHA-256 manifest and a credential scan.

**Web application behaviour:**
- Every stage runs as a background job with a live log.
- Only one job runs at a time; a second request gets HTTP 409.
- Jobs are persisted. A job that was running when the server stopped is marked `interrupted` and can be retried.
- Packages are keyed by slug, so a retry never duplicates a task.
- A validation retry gets a new run ID; earlier evidence is never deleted.

The full pipeline was run from the web application: job `ba14c4c97e`, 14:25:50–14:35:18 UTC.

| Stage | Duration (s) |
|---|---|
| analyze | 0.2 |
| discover | 0.1 |
| build | 126.0 |
| diversity | 0.0 |
| validate | 439.7 |

## 8. Quality assurance

**Quality gate:** `output/quality/<task>.json`, 14 checks, the blocking ones marked as such:
- feature, not bugfix;
- not already upstream;
- baseline commit;
- reference applies;
- reference touches library files only;
- syntax;
- lint;
- instruction quality;
- tests detect the missing feature;
- reference passes the feature tests;
- regression suite valid;
- tests meaningful;
- package structure;
- `harbor lint`.

| Task | Score | Accepted |
|---|---|---|
| retry, choice prompt, async, option grouping, manpage | 100 | yes |
| custom-help-sections | 84.6 | **no**: one feature test already passes on the baseline, and 7 feature tests fail with its own reference |

**Software tests:**
- 52 pytest tests: pipeline units, API, auth, input validation, path traversal, provider status and error redaction, job persistence, regression merge, export, secret scan, production traceback hiding.
- A Playwright smoke test of 10 pages × 3 viewports: 32 checks, 0 failures.
- `pip-audit`: no known vulnerabilities in any requirements file.
- An export credential scan: 0 findings.

**Security** (see PROJECT_AUDIT §7):
- Bearer-token auth; without a token, actions are accepted from localhost only; production refuses to start without a token.
- Strict input patterns and directory confinement.
- CSP and the other security headers; no CORS.
- AI keys stay on the server, and errors are redacted.
- Tracebacks are kept out of job logs in production.
- The container runs as a non-root user.

## 9. Diversity

Source: `output/task_diversity_report.json`.
- **Dimensions:** objective, behaviour, acceptance, implementation, tests.
- **Rule:** a pair is too similar if the mean similarity is > **0.35**, or if two or more dimensions are > 0.5.
- **Pairs:** 15 pairs among the 6 built tasks, none too similar.
- **The 10 pairs among the 5 selected tasks:** mean 0.031–0.133. The highest is async vs retry (0.133); its largest dimension is tests, at 0.25. Two pairs share one file: async and option grouping both change `src/click/core.py`, and choice prompt and retry both add an export to `src/click/__init__.py`. Their implementation similarity is still below the dimension threshold.
- **Selected, in priority order:** retry, interactive choice prompt, async, option grouping, manpage.

## 10. Results

Run `20261205T142757Z`, from `validation/runs/20261205T142757Z/`.

| # | Task | lint | NOP | Oracle | fail_to_pass (NOP → Oracle) | pass_to_pass | New failures vs baseline (NOP / Oracle) |
|---|---|---|---|---|---|---|---|
| 1 | click-retry-decorator | pass | 0.0 | 1.0 | 0/15 → 15/15 | 2410/2410 | 0 / 0 |
| 2 | click-interactive-choice-prompt | pass | 0.0 | 1.0 | 0/14 → 14/14 | 2410/2410 | 0 / 0 |
| 3 | click-async-command-support | pass | 0.0 | 1.0 | 0/10 → 10/10 | 2410/2410 | 0 / 0 |
| 4 | click-option-grouping | pass | 0.0 | 1.0 | 0/8 → 8/8 | 2410/2410 | 0 / 0 |
| 5 | click-manpage-generation | pass | 0.0 | 1.0 | 0/5 → 5/5 | 2410/2410 | 0 / 0 |

- No trial recorded an exception.
- Every regression run, including the untouched baseline, shows the same 24 failures. All of them are in `tests/test_utils/test_echo_via_pager.py`, because the image has no `less` pager. They are excluded from `pass_to_pass` and never counted as passes.
- The earlier run `20261205-final`, made with the previous manpage and retry references, also gave NOP 0.0 and Oracle 1.0 for all five tasks. It is kept as it was.
- **Async "Oracle 0.0":** that result is pre-audit evidence (`evidence/async-oracle`), caused by an environment error (`No module named 'click'`). It is kept unchanged and explained in AUDIT_REPORT.md. The re-authored async task scores Oracle 1.0 in both later runs.

## 11. Limitations

The full list is in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md). The main ones:
- **Not publicly deployed.** No hosting account or credentials were available.
- **Live AI discovery is untested,** because no Groq key was available. Discovery replays the stored Groq batches.
- **The Windows PowerShell scripts have not been run on Windows.**
- **One repository:** Click only. The analyzer is generic, but rules and tasks were produced only for Click.
- **Small test counts:** the manpage task has only 5 feature tests.
- **custom-help-sections stays rejected.**
- **The validation worker is not containerised.** It needs Docker and Harbor on the host.
- **No human review** of task difficulty or instruction clarity beyond the automated instruction-quality check.

## 12. Future work

- Run live discovery with a Groq key, and probe and build the 3 accepted but unbuilt ideas plus the i18n idea.
- Re-author the custom-help-sections tests and reference, then send it through the same gates.
- Add more feature tests for the manpage task.
- Measure difficulty by running real agents (not just NOP and Oracle) and recording their pass rates.
- Add a containerised Harbor worker using the host Docker socket, tested end to end, and a results-sync path to a separate web tier.
- Point the factory at a second repository to test how generic it is.

## 13. Installation

See [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md) for Linux, macOS and Windows, and [DEPLOYMENT.md](DEPLOYMENT.md) for servers.

**Linux/macOS (verified):**
```bash
git clone https://github.com/saran-304/Innodata-taskforge.git && cd Innodata-taskforge
git checkout claude/taskforge-web-repair-20261205
cd click-task-factory && scripts/setup.sh && scripts/start.sh      # http://127.0.0.1:8000
```

**Windows (not verified):**
```powershell
powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File click-task-factory\scripts\start.ps1
```

**Container (web tier):**
```bash
cp .env.example .env      # set TASKFORGE_API_TOKEN
docker compose up -d --build
```

## 14. Reproduction

```bash
cd click-task-factory
.venv/bin/python -m pytest -q tests_pipeline                 # 52 tests
.venv/bin/python -m taskforge all                            # analyze → … → validate (~10 min with warm images)
.venv/bin/python -m taskforge export                         # submission/ + submission.zip
```

You can also use **Task Factory → Run full pipeline** in the dashboard.

To check one task by hand:
```bash
harbor lint harbor-tasks/click-retry-decorator
harbor run -p harbor-tasks/click-retry-decorator -a oracle -k 1 -o /tmp/v --no-delete -y
cat /tmp/v/*/*/verifier/reward.txt
```

## 15. Screenshots

The screenshots are in `docs/screenshots/` (in the export: `demo/screenshots/`). They were taken from the running application by the smoke test at device scale 2:
- desktop: all 10 pages (`desktop-<page>.png`);
- tablet and phone: overview, tasks, Harbor validation and Task Factory.

## 16. Evidence

| Evidence | Location |
|---|---|
| Harbor trials (`result.json`, `reward.txt`, `grading.json`, stdout, JUnit, artifacts) | `click-task-factory/validation/runs/20261205T142757Z/<task>/{nop,oracle}/` |
| Lint output | `…/<task>/lint/` |
| Untouched-baseline regression evidence | `…/<task>/baseline_untouched/` |
| Earlier run | `validation/runs/20261205-final/` |
| Pre-audit runs | `validation/manpage-*`, `evidence/` |
| Merged report | `output/validation_report.json` (per-task `run_id`, `regression` comparison) |
| Quality, classification, references | `output/quality/`, `output/classification/`, `output/reference/` |
| Pipeline and job records | `output/pipeline_run.json`, `output/jobs.json` |
| Provider test log | `output/ai_provider_tests.jsonl` |

## 17. Packages

`click-task-factory/harbor-tasks/<task>/`, exported as `submission/generated_tasks/task_0N/<task>/`. Each package contains:
- `task.toml`, `instruction.md`, `README.md`;
- `environment/`: Dockerfile, `BASELINE.json`, the baseline tarball and wheels;
- `solution/`: `solve.sh`, `solution.patch`, `apply_patch.py`;
- `tests/`: `test.sh`, `grade.py`, `test_outputs.py`, `fail_to_pass.json`, `pass_to_pass.json`.

You can download packages from the web application (**Generated Tasks → Download**). The rejected package returns HTTP 409.

## 18. SHA-256 manifest

`submission/MANIFEST.json` (schema `taskforge/manifest/v2`) lists every exported file with its SHA-256 and, where it applies, its task and validation run. The same hashes are in `submission/SHA256SUMS.txt`, which can be checked with `sha256sum -c`. The ZIP's own hash is in `submission.zip.sha256`; it can't be included in this report, because the report is inside the ZIP. The manifest also records the credential scan: patterns, forbidden names and 0 findings.

---

## Remaining actions for the owner

1. **Push the branch.** The cloud session could not push: GitHub answered 403, because the Claude GitHub App has no access to `saran-304/Innodata-taskforge`. Either grant the app access, or apply the delivered bundle locally and push:
   ```bash
   git fetch /path/to/taskforge-web-repair.bundle claude/taskforge-web-repair-20261205:claude/taskforge-web-repair-20261205
   git push -u origin claude/taskforge-web-repair-20261205
   ```
2. **Deploy**, if a public URL is wanted. Use a Linux VM or a container host with a volume (DEPLOYMENT.md), set `TASKFORGE_API_TOKEN`, and put a TLS proxy in front. Vercel is not suitable.
3. **Live AI:** set `GROQ_API_KEY` on the server, then use **AI Feature Discovery → Test connection**, then **Run discover** in `live` mode.
4. **Windows:** run `scripts\setup.ps1`, `start.ps1` and `test.ps1` once on Windows with Docker Desktop, and report any problems.
5. **Manual review:** read the five `instruction.md` files and spot-check one Harbor trial per task.

## Delivery checklist

| Item | State |
|---|---|
| Original branding, architecture and working features preserved | done |
| PROJECT_AUDIT.md written first, with post-repair status | done |
| Web application sections A–H (Overview, AI Discovery, Task Factory, Task Management, Harbor Validation, Quality & Diversity, Analytics, Export) | done; responsive, smoke-tested |
| Five tasks inspected; changed tasks validated again; custom-help-sections rejected | done |
| Regression comparison: baseline vs NOP vs Oracle, with new failures reported separately | done (0 new) |
| AI provider configuration, server-side keys, connection test, replay vs live labelled | done; **live call untested (no key)** |
| Persistence across restarts, protected endpoints, no secrets sent to the browser | done |
| `.env.example`, start and test scripts | done; **PowerShell scripts unverified** |
| Deployment preparation and local container check | done; **no public deployment** |
| Automated tests | 52 pytest + 32 smoke checks pass |
| FINAL_REPORT, INSTALLATION_GUIDE, VALIDATION_REPORT, ARCHITECTURE, `submission.zip` | done |
| Commit on a new branch | done; **push blocked (403)**, bundle delivered |
