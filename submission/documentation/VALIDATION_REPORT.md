# Validation Report

Every number below was copied from files that Harbor and the TaskForge grader wrote:
`result.json`, `verifier/reward.txt`, `verifier/grading.json` and `verifier/test-stdout.txt`
for each trial, plus `harbor lint` output. The machine-readable form is
`click-task-factory/output/validation_report.json`. Its `all_valid` field is `true`.

## Run

| Item | Value |
|---|---|
| Run ID | `20261205-final` |
| Date | 2026-12-05, 13:49–13:57 UTC |
| Command | `python -m taskforge validate --run-id 20261205-final` |
| Harbor | 0.25.0 (`harbor run -p <task> -a nop|oracle -k 1 -o <dir> --no-delete -y`) |
| Host | Linux cloud container, Docker 29.9.3, Compose 5.7.1 |
| Repository | pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` ("Release version 8.5.1") |
| Evidence | `click-task-factory/validation/runs/20261205-final/<task>/{lint,nop,oracle}/` |

## Results

| # | Task | `harbor lint` | NOP reward | Oracle reward | fail_to_pass (NOP → Oracle) | pass_to_pass (NOP / Oracle) |
|---|---|---|---|---|---|---|
| 1 | click-retry-decorator | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/15 → 15/15 | 2410/2410 · 2410/2410 |
| 2 | click-interactive-choice-prompt | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/14 → 14/14 | 2410/2410 · 2410/2410 |
| 3 | click-async-command-support | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/10 → 10/10 | 2410/2410 · 2410/2410 |
| 4 | click-option-grouping | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/8 → 8/8 | 2410/2410 · 2410/2410 |
| 5 | click-manpage-generation | pass (exit 0, `[]`) | **0.0** | **1.0** | 0/5 → 5/5 | 2410/2410 · 2410/2410 |

None of the ten trials recorded an exception (`exception_info` is null in every `result.json`).
`reward.txt` agrees with `result.json` in all ten trials.

On the NOP runs, the feature tests fail on the untouched baseline:
- For four tasks the tests fail outright (for example, `15 failed` for the retry task).
- For the manpage task the test module cannot be imported (`collected 0 items / 1 error`), because `click.manpage` does not exist at the baseline.

Click's regression suite passes in both modes. NOP leaves the baseline untouched, so the regression suite on NOP is the baseline itself. On Oracle it shows that the reference patch breaks nothing.

### Trial directories

| Task | NOP | Oracle |
|---|---|---|
| retry | `nop/2026-12-05__13-49-39/click-retry-decorator__VnAN67x` | `oracle/2026-12-05__13-50-21/click-retry-decorator__bd92DNm` |
| choice prompt | `nop/2026-12-05__13-51-07/click-interactive-choice-prompt__jKm4YRi` | `oracle/2026-12-05__13-51-50/click-interactive-choice-prompt__yzhVFWe` |
| async | `nop/2026-12-05__13-52-36/click-async-command-support__G347EX2` | `oracle/2026-12-05__13-53-19/click-async-command-support__6i8ttVs` |
| option grouping | `nop/2026-12-05__13-54-05/click-option-grouping__skgcZjx` | `oracle/2026-12-05__13-54-48/click-option-grouping__nsfCjQ7` |
| manpage | `nop/2026-12-05__13-55-34/click-manpage-generation__YyZMirr` | `oracle/2026-12-05__13-56-17/click-manpage-generation__3X2Q7d7` |

Each NOP or Oracle run took 42–45 s; the paths are relative to `validation/runs/20261205-final/<task>/`.

## Regression suite details

The regression line in every trial reads:
`24 failed, 2410 passed, 24 skipped, 31000 deselected, 1 xfailed`.

Every one of the 24 failures is in `tests/test_utils/test_echo_via_pager.py`; I checked this from `regression_junit.xml` in all five Oracle trials.
- The same 24 tests fail on the untouched baseline in this image, because `python:3.12-slim` has no `less` pager.
- The classifier therefore leaves them out of `pass_to_pass` (see `output/classification/<task>.json`, `baseline_counts`).
- They are not counted as passes anywhere.

The 24 skips and the 31,000 deselected stress iterations come from Click's own test markers and its `pyproject.toml` configuration.

## How reward is computed

`tests/test.sh` runs the feature tests and then Click's suite, writing JUnit XML for each.
`tests/grade.py` then sets `reward = 1` only if every ID in `fail_to_pass.json` and every ID in `pass_to_pass.json` is reported as passed. If a report is missing, the reward is 0.

The test lists were fixed before the Harbor runs by `python -m taskforge build`. That step runs each package's own `test.sh` in its own image, with `--network none`:
- once on the baseline;
- once after `solve.sh`.

## Rejected task (not counted)

`click-custom-help-sections` was built and classified, but the quality gate rejected it:
- one feature test passes on the baseline;
- seven feature tests fail even with the reference applied.

It was not sent to Harbor. It is not one of the five tasks.

## Pre-audit evidence (kept unchanged)

The earlier runs stay in `click-task-factory/validation/` and `click-task-factory/evidence/`. They appear on the dashboard under *Evaluation Analytics → Validation history* as they are:
- the manpage Oracle at `validation/manpage-oracle-clean-patch/2026-12-03__21-53-52` = 1.0;
- `manpage-oracle-final` = 0.0;
- the async runs, flagged as environment errors (`No module named 'click'`).

`AUDIT_REPORT.md` explains each of them.

## Reproduce

```bash
cd click-task-factory
python -m taskforge validate --run-id my-rerun        # all five: lint + NOP + Oracle
# or one task by hand
harbor lint harbor-tasks/click-retry-decorator
harbor run -p harbor-tasks/click-retry-decorator -a nop    -k 1 -o /tmp/v-nop    --no-delete -y
harbor run -p harbor-tasks/click-retry-decorator -a oracle -k 1 -o /tmp/v-oracle --no-delete -y
cat /tmp/v-oracle/*/*/verifier/reward.txt /tmp/v-oracle/*/*/verifier/grading.json
```
