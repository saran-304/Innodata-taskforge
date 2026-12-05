# TaskForge AI — Project Audit Report

Audit date: 2026-12-05
Audited revision: `768ea4868f40d849d65071beb3124f64569196e7` (repository `saran-304/innodata-taskforge`)
Backup: git tag `pre-audit-backup-20261205` plus a full `git bundle` taken before any change.

All findings below come from reading the files and re-running checks in a Linux container. Rewards
were read from each run's own `result.json` and `verifier/test-stdout.txt`; none are copied from
the old README.

## 0. Baseline verification

| Check | Result |
|---|---|
| `pallets/click` cloned, `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` checked out | OK — "Release version 8.5.1", 2026-11-05 |
| `version` in `pyproject.toml` at that commit | `8.5.1` |
| `task.toml` / Dockerfiles of every existing task reference `cf19179e…` | OK |
| `baseline-evidence.txt` (repo root) | **Inconsistent**: records `08b803cf32ce…`, which is `8.5.1-28-g08b803c`, a commit *after* the baseline, not an ancestor of it. That evidence does not describe the mandatory baseline. Kept unchanged for history; superseded by the factory's generated `repository_analysis.json`. |
| `click-manpage-work/` and `click-task-factory/click-test/` | Plain copies of Click (no `.git`), already modified (contain `manpage.py`, `prompt_choice`, `retry` tests). Not usable as a verified baseline. Kept but not used. |

## A. Fully working components

1. **Manpage generation task — reference solution and feature tests.** `click.manpage.make_man_page`
   patch applies cleanly to the baseline; 5/5 feature tests pass with it and fail (ImportError) without it.
2. **Manpage Harbor evidence.** `validation/manpage-nop-final/2026-12-03__21-43-41` → reward 0.0;
   `validation/manpage-oracle-clean-patch/2026-12-03__21-53-52` → reward 1.0 (5 passed).
3. **Retry decorator reference + tests.** Patch applies; 9/9 tests fail on baseline, 9/9 pass with patch (host run).
4. **Repository analysis / code-intelligence modules** (`repository.py`, `intelligence.py`, `discovery.py`):
   AST-based inventory works, but paths are hard-coded to a Windows directory.
5. **AI provider adapter** (`ai_provider.py`): Gemini → Groq fallback, keys read from environment. No secrets committed (grep for key patterns found none).

## B. Partially working components

1. **Manpage task package** — validated, but `tests/test.sh` runs only the 5 feature tests.
   **No regression (pass_to_pass) tests are run**, so the requirement "any regression failure → reward 0"
   is not enforced. No `fail_to_pass.json` / `pass_to_pass.json`. Duplicate `solution.patch` at package root.
   `tests/Dockerfile` is unused in `shared` mode. Files carry UTF-8 BOMs.
2. **AI discovery** (`ai_discovery.py`, `discovery-batch*.json`) — produced candidates, but the
   follow-on `task_generator.py` **generated 0 packages** (`draft-packages/generation-report.json`:
   `generated_count: 0, failed_count: 5`, errors: invalid diffs, Gemini quota exhaustion, Groq JSON failure).
3. **Verification** (`verification.py`) — keyword search only; no execution-based novelty check.
4. **FastAPI backend** (`main.py`) — exposes analysis/discovery endpoints only; no validation,
   quality, analytics or export endpoints; no UI. `requirements.txt` omits `groq`, `google-genai`, `python-dotenv`.
5. **Retry / prompt-choice / help-sections / option-grouping packages** — have `instruction.md`,
   `solution.patch`, a test file and a Dockerfile, but **no `solution/solve.sh` and no `tests/test.sh`**,
   so Harbor cannot run them. Never validated (FINAL_REPORT says "NOT RUN").

## C. Broken components

| Component | Root cause (verified) |
|---|---|
| **Async command support — Oracle 0.0** | (1) `task.toml` sets `environment_mode = "separate"`, so the verifier runs in a fresh container built from `tests/Dockerfile` with an untouched Click; the oracle's edit to `/app/src/click/core.py` is never seen (`result.return_value` is the un-awaited coroutine). (2) `solution/solve.sh` begins with a UTF-8 BOM (`/solution/solve.sh: line 1: ﻿#!/bin/bash: No such file or directory`). (3) The first oracle run and the NOP run crashed with `ModuleNotFoundError: No module named 'click'` (verifier image). The NOP 0.0 is therefore an **environment crash**, not a genuine feature-test failure. |
| `prompt_choice` reference | With the patch applied the test run never finishes and was killed for running out of memory: the reference loops forever on end-of-input. |
| `custom-help-sections` reference | 7/8 feature tests fail **with** the patch; its `pass_to_pass.json` lists the feature tests themselves. |
| `option-grouping` reference | `git apply` → `error: corrupt patch at line 95`. |
| `task_generator.py` | Requires an LLM to emit a full diff in one shot; 0/5 succeeded. |
| `backend/app/test_*.py` | Not unit tests — they call live LLM APIs at import time (break `pytest` collection without keys). |

## D. Missing mandatory requirements

- Five Harbor-valid tasks with NOP 0.0 / Oracle 1.0: **only 1 of 5** (manpage).
- Regression (pass_to_pass) enforcement in any verifier: **missing**.
- `fail_to_pass.json` / `pass_to_pass.json` computed by execution: **missing** (hand-written, one wrong).
- Task diversity / similarity check: **missing** (`task_diversity_report.json` absent).
- Automated quality gate with per-task reports: **missing**.
- Harbor validation engine with machine-readable reports: **missing** (manual commands only).
- `harbor lint` evidence: claimed in docs but **no lint output stored**.
- Dashboard: `frontend/` referenced in README **does not exist**.
- Submission folder, architecture / methodology / validation / installation / demo / limitations docs: **missing**.
- Pipeline unit tests: **missing**.
- Offline task execution: every Dockerfile `git clone`s from GitHub and `pip install`s from PyPI at build time.

## E. Duplicate or low-quality tasks

- `custom-help-sections` and `option-grouping` both change how `Command.format_help` lays out
  the options section. Expect high overlap; only one should be in the final five (decided by the
  diversity engine, not by title).
- Async task tests used `result.output == "async works\n"` — acceptable, but there was no test for
  awaitables in groups or for running inside an existing event loop.
- Manpage tests are few (5) and mostly substring checks; acceptable but light.

## F. Incorrect validation results / claims

- README/FINAL_REPORT cite `validation/manpage-oracle-final/` as the Oracle evidence; that run's
  `result.json` shows **reward 0.0** (ModuleNotFoundError). The genuine 1.0 is in
  `manpage-oracle-clean-patch/`. Runs `manpage-oracle-pytest-fix` and `manpage-oracle-shared/21-49-35` are also 0.0;
  `manpage-nop`, `manpage-nop-fixed`, `manpage-oracle-shared/21-48-34` errored (RewardFileNotFoundError / CancelledError).
- "Harbor lint passed" — no stored evidence.
- Async NOP 0.0 is an environment crash (see C), not a valid NOP signal.
- `evidence/retry-nop/nop-test.log`, `evidence/retry-oracle/oracle-test.log` are local pytest logs, not Harbor runs.
- README "Patch format: placeholder hashes" — patches for 3 of 4 new tasks actually apply; only option-grouping is corrupt.

## G. Missing documentation / submission artifacts

ARCHITECTURE, TECHNICAL_DOCUMENTATION, TASK_GENERATION_METHODOLOGY, VALIDATION_REPORT,
INSTALLATION_GUIDE, DEMO_SCRIPT, KNOWN_LIMITATIONS, submission directory, model/tool declaration,
root README (currently a 1-line title).

## Remediation plan (executed in this order)

1. Keep all evidence (`validation/`, `evidence/`) untouched; new runs go to `validation/runs/`.
2. Build `taskforge/` package: analyzer → discovery → task sources → builder → test classifier
   (computes fail_to_pass / pass_to_pass by execution) → quality gate → diversity → Harbor engine → reports → export.
3. Make task environments self-contained: the baseline is vendored via `git archive cf19179…`
   (file hashes verified against `git ls-tree`), Python test dependencies are vendored as wheels,
   so builds and runs need no network apart from the base image.
4. Verifier runs feature tests **and** the full Click regression suite; reward 1 only if every
   fail_to_pass and every pass_to_pass test passes.
5. Fix async (shared mode, no BOM, real patch), prompt_choice (EOF handling), option-grouping (regenerate patch);
   keep manpage reference unchanged.
6. Run `harbor lint`, NOP and Oracle for every task; store raw output plus machine-readable summaries.
7. Dashboard served by the existing FastAPI backend, reading only generated reports.
