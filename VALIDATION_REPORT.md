# Validation Report

Every number below was copied from files that Harbor and the TaskForge grader wrote:
`result.json`, `verifier/reward.txt`, `verifier/grading.json` and `verifier/test-stdout.txt` for each trial, plus the `harbor lint` output. The machine-readable form is `click-task-factory/output/validation_report.json`. Its `all_valid` field is `true` over the five selected tasks.

## 1. Current run

| Item | Value |
|---|---|
| Run ID | `20261205T142757Z` |
| Date | 2026-12-05, 14:27:57–14:35:16 UTC (validate stage 439.7 s) |
| How it was started | Full pipeline from the web application: `POST /api/actions/pipeline`, job `ba14c4c97e` (analyze → discover → build → diversity → validate → export) |
| Harbor | 0.25.0 (`harbor run -p <task> -a nop\|oracle -k 1 -o <dir> --no-delete -y`) |
| Host | Linux cloud container, Docker 29.9.3, Compose 5.7.1 |
| Repository | pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` ("Release version 8.5.1"); the baseline clone was not modified |
| Evidence | `click-task-factory/validation/runs/20261205T142757Z/<task>/{lint,nop,oracle,baseline_untouched}/` |

### Why the tasks were validated again

Two reference patches changed in this repair, so every package was rebuilt and validated again:

- **`click-manpage-generation`**:
  - The old patch had a ruff finding that the quality gate had missed. The gate ran ruff with Click's `fix = true` setting, so ruff fixed the problem in the scratch worktree and reported nothing.
  - The gate now runs `ruff check --no-fix`. I cleaned up the patch, and the old one is kept at `task_sources/click-manpage-generation/history/reference.pre-cleanup.patch`.
  - The UTF-8 BOM noted in the audit was the first character of the new `click/manpage.py` in the old patch. In run `20261205-final` the Oracle's `artifacts/app/src/click/manpage.py` still starts with `ef bb bf`. The cleaned patch removes it, and the `manpage.py` that the current Oracle produced starts with `"""` (`22 22 22`).
  - The cleanup also split one combined import line and shortened two lines that were over 88 characters. Behaviour is unchanged: the same 5 feature tests pass.
  - `task_sources/click-manpage-generation/instruction.md` still starts with a BOM, kept as authored. The builder reads it as `utf-8-sig`, so the packaged `instruction.md` has none.
- **`click-retry-decorator`**:
  - `--no-fix` revealed an import-order finding. It has been fixed, and the original is kept at `task_sources/click-retry-decorator/history/reference.pre-cleanup.patch`.

The three other tasks did not change. They were validated again in the same run so that all five results come from one run.

## 2. Results

| # | Task | `harbor lint` | NOP reward | Oracle reward | fail_to_pass (NOP → Oracle) | pass_to_pass (NOP / Oracle) |
|---|---|---|---|---|---|---|
| 1 | click-retry-decorator | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/15 → 15/15 | 2410/2410 · 2410/2410 |
| 2 | click-interactive-choice-prompt | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/14 → 14/14 | 2410/2410 · 2410/2410 |
| 3 | click-async-command-support | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/10 → 10/10 | 2410/2410 · 2410/2410 |
| 4 | click-option-grouping | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/8 → 8/8 | 2410/2410 · 2410/2410 |
| 5 | click-manpage-generation | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/5 → 5/5 | 2410/2410 · 2410/2410 |

- None of the ten trials recorded an exception: `exception_info` is null in every `result.json`.
- `reward.txt` agrees with `result.json` and `grading.json` in all ten trials.
- **NOP:** the feature tests fail on the untouched baseline. For four tasks the pytest summary is `N failed`. For the manpage task the test module cannot be imported (`collected 0 items / 1 error`), because `click.manpage` does not exist at the baseline. Any form of failure counts as not passed.
- **Oracle:** all feature tests pass, for example `15 passed` for the retry task.

### Trial directories

Paths are relative to `validation/runs/20261205T142757Z/<task>/`. Each trial took 36–39 s.

| Task | NOP | Oracle |
|---|---|---|
| retry | `nop/2026-12-05__14-28-00/click-retry-decorator__HBbCMue` | `oracle/2026-12-05__14-28-45/click-retry-decorator__M6iDmEF` |
| choice prompt | `nop/2026-12-05__14-29-29/click-interactive-choice-prompt__eg4rvPL` | `oracle/2026-12-05__14-30-13/click-interactive-choice-prompt__9Zd6dQ6` |
| async | `nop/2026-12-05__14-30-59/click-async-command-support__2bs7Fhx` | `oracle/2026-12-05__14-31-42/click-async-command-support__pihKGNY` |
| option grouping | `nop/2026-12-05__14-32-27/click-option-grouping__PBTTXNJ` | `oracle/2026-12-05__14-33-08/click-option-grouping__Ft8kAp7` |
| manpage | `nop/2026-12-05__14-33-52/click-manpage-generation__kGJXDXC` | `oracle/2026-12-05__14-34-35/click-manpage-generation__jezksWA` |

## 3. Regression comparison: untouched baseline vs NOP vs Oracle

For each task the factory now keeps three regression results side by side:

- **Baseline:** the untouched baseline image. During `build`, the task's own `tests/test.sh` ran with `--network none` before any patch was applied. The results are copied into the run as `baseline_untouched/`.
- **NOP:** the NOP agent's Harbor trial.
- **Oracle:** the Oracle agent's Harbor trial.

`taskforge/regression.py` compares the test IDs from the three `regression_junit.xml` files. It reports any test that fails under NOP or Oracle but passed on the baseline as **newly failing**, separately from tests that already failed on the baseline.

| Task | pass_to_pass total | Baseline: p2p passed / failing | NOP: p2p passed / failing / **new** | Oracle: p2p passed / failing / **new** | No new failures |
|---|---|---|---|---|---|
| retry | 2410 | 2410 / 24 | 2410 / 24 / **0** | 2410 / 24 / **0** | yes |
| choice prompt | 2410 | 2410 / 24 | 2410 / 24 / **0** | 2410 / 24 / **0** | yes |
| async | 2410 | 2410 / 24 | 2410 / 24 / **0** | 2410 / 24 / **0** | yes |
| option grouping | 2410 | 2410 / 24 | 2410 / 24 / **0** | 2410 / 24 / **0** | yes |
| manpage | 2410 | 2410 / 24 | 2410 / 24 / **0** | 2410 / 24 / **0** | yes |

**The 24 failures that already exist.**
- The regression line in every trial, and on the baseline, reads `24 failed, 2410 passed, 24 skipped, 31000 deselected, 1 xfailed`.
- All 24 failures are in `tests/test_utils/test_echo_via_pager.py` (`baseline_failure_files` in the report).
- They fail on the untouched baseline as well, because `python:3.12-slim` has no `less` pager. So they are left out of `pass_to_pass` and are never counted as passes.
- The 24 skips and the 31,000 deselected stress iterations come from Click's own test markers and its `pyproject.toml`.

The comparison appears in the dashboard (*Quality & Diversity → Regression comparison*), at `GET /api/regression`, and in each task's `regression` field in `validation_report.json`.

## 4. How reward is computed

`tests/test.sh` runs the feature tests and then Click's suite, and writes JUnit XML for each. `tests/grade.py` then sets `reward = 1` only if every ID in `fail_to_pass.json` and every ID in `pass_to_pass.json` is reported as passed. If a report is missing, the reward is 0.

The test lists were fixed before the Harbor runs by the `build` stage. It runs each package's own `test.sh` in that package's own image, with `--network none`: once on the baseline and once after `solve.sh`.

## 5. Rejected task (not counted)

`click-custom-help-sections` was rebuilt and classified in this run. The quality gate rejected it again (score 84.6) on two blocking checks:

- **`tests_detect_missing_feature`:** `test_no_help_sections` already passes on the baseline, and zero tests qualify as fail_to_pass.
- **`reference_passes_feature_tests`:** seven feature tests still fail with the reference applied:
  - `test_help_section_before_options`
  - `test_help_section_content_wrapping`
  - `test_help_section_preserves_epilog`
  - `test_help_section_with_group`
  - `test_help_section_with_multiline_content`
  - `test_multiple_help_sections`
  - `test_single_help_section`

It was not sent to Harbor, it is not one of the five tasks, and it cannot be downloaded from the web application (HTTP 409). Repairing it would mean re-authoring both the reference and the tests; that was not done in this repair, so the task stays rejected.

## 6. Earlier runs (kept unchanged)

| Run | What it validated | Result | Location |
|---|---|---|---|
| `20261205-final` (13:49–13:57 UTC) | The same five tasks, with the earlier manpage and retry reference patches | lint pass; NOP 0.0 and Oracle 1.0 for all five; `all_valid: true` | `validation/runs/20261205-final/` |
| Pre-audit runs | Manpage and async attempts made before the audit | manpage Oracle at `validation/manpage-oracle-clean-patch/2026-12-03__21-53-52` = 1.0; `manpage-oracle-final` = 0.0; the async runs were environment errors (`No module named 'click'`, Oracle 0.0) | `validation/`, `evidence/`; explained in `AUDIT_REPORT.md` |

The dashboard lists every run under *Evaluation Analytics → Validation history*, exactly as recorded. `validation_report.json` keeps the latest result per task. Each entry carries its own `run_id`, and the report records the set of runs it draws on (`runs`).

## 7. Automated tests and checks (this repair)

| Check | Command | Result |
|---|---|---|
| Factory, API and security tests | `cd click-task-factory && python -m pytest -q tests_pipeline` | **52 passed** |
| Browser smoke test: 10 pages × desktop (1440×900), tablet (820×1180) and phone (390×844); console errors, page errors, HTTP 5xx, error boxes, horizontal overflow, mobile drawer | `node tests_frontend/smoke.js http://127.0.0.1:8000 <outdir>` | **32 checks, 0 failures** |
| Dependency audit | `pip-audit -r requirements.txt`, `-r requirements-legacy-ai.txt` and `-r requirements-web.txt` | "No known vulnerabilities found" for all three |
| Credential scan of the export | part of `python -m taskforge export` | 0 findings (see `submission/MANIFEST.json`) |
| Live AI discovery with no key | `POST /api/actions/discover {"mode":"live"}` | Job failed with `LLMNotConfigured: live discovery requested but no provider key is configured on the server (set GROQ_API_KEY)`. `feature_discovery.json` unchanged (md5 before and after `4f5a576194ff2678ed7abff1c2e6827d`). Later, after the manpage provenance text in `spec.json` was corrected, it was regenerated by a stored-replay discover job (`6d5b8b23ed`, `auto` mode, same 18 candidates and counts) |
| Provider connection test with no key | `POST /api/ai/providers/groq/test` | `ok: false`, `error_kind: missing_credentials`, recorded in `output/ai_provider_tests.jsonl` |
| Job persistence | restart the server | job history kept; a job that was running is shown as `interrupted` and can be retried (also covered by a test) |

**Not verified:**
- the Windows PowerShell scripts (no Windows machine was available);
- live Groq discovery (no key);
- public hosting.

## 8. Deployment check

This was run in the Linux build container on 2026-12-05.

**Build.** `docker build --secret id=pip_ca,src=<proxy CA> -t taskforge-web .`
- The build session's network goes through a TLS-intercepting proxy, so pip inside the build first failed with `CERTIFICATE_VERIFY_FAILED`.
- The Dockerfile now accepts that CA as an optional BuildKit secret. It is mounted only while `pip install` runs and is not stored in any layer.
- Without the secret, the build is the same as before.

| Check | Observed |
|---|---|
| Image | `taskforge-web:latest`, `sha256:f88ca5b9c539…`, 351 MB on disk; `User=taskforge`, `TASKFORGE_ENV=production` |
| Secrets in the image | no `.env`, no CA bundle; `/run/secrets` absent at run time; `PIP_CERT` unset |
| `docker run taskforge-web` without a token | exit 1: `RuntimeError: TASKFORGE_ENV=production requires TASKFORGE_API_TOKEN to be set` |
| `GET /api/health` | `{"status":"healthy","product":"TaskForge AI","version":"1.1.0","environment":"production","output_dir_writable":true}` |
| `GET /` | 200, `text/html`, 52,750 bytes |
| Security headers | `nosniff`, `X-Frame-Options: DENY`, `no-referrer`, CSP `default-src 'self'; … frame-ancestors 'none'` |
| `POST /api/actions/analyze` without a token, or with a wrong token | **401** `missing or invalid API token` |
| `POST /api/actions/build` with the token | **503** `build needs a reachable Docker daemon on this server: 'docker' not found on PATH`; recorded results are not touched |
| `/docs` (OpenAPI) | 404 (disabled in production) |
| `GET /api/overview` | the same five tasks with NOP 0.0 and Oracle 1.0, run `20261205T142757Z`, and custom-help-sections not accepted |
| Process user | `uid=10001(taskforge)` |
| Docker `HEALTHCHECK` | `healthy` |
| `docker compose up -d` (temporary `.env` from `.env.example` plus a generated token; `TASKFORGE_PORT=8020` because the dev server used 8000) | healthy; `/` 200; action without a token 401 |
| Persistence across container re-creation | `diversity` job `540fcb0b40` started with the token, `succeeded`; after `docker compose down` and `up` the job was still listed (volume `taskforge-output`) |

The temporary `.env` was deleted, and the compose project was removed with `down -v`.

**Not done:** deployment to a public host. No hosting account or credentials were available, so there is no public URL. See [DEPLOYMENT.md](DEPLOYMENT.md) and [FINAL_REPORT.md](FINAL_REPORT.md) §Remaining actions.

## 9. Reproduce

```bash
cd click-task-factory
python -m taskforge validate --run-id my-rerun        # all five: lint + NOP + Oracle + regression comparison
# or one task by hand
harbor lint harbor-tasks/click-retry-decorator
harbor run -p harbor-tasks/click-retry-decorator -a nop    -k 1 -o /tmp/v-nop    --no-delete -y
harbor run -p harbor-tasks/click-retry-decorator -a oracle -k 1 -o /tmp/v-oracle --no-delete -y
cat /tmp/v-oracle/*/*/verifier/reward.txt /tmp/v-oracle/*/*/verifier/grading.json
```

`validate` needs a previous `build` (which also stores the untouched-baseline results). Running it from the web application's Task Factory page does the same thing.
