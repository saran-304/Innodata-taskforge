# Task Generation Methodology

All numbers referenced here are produced by the pipeline and stored in
`click-task-factory/output/`. This document explains *how* they are produced.

## 1. Repository analysis (Module A)

* `git cat-file -t cf19179e…` must be `commit`; the analyzer records author, date,
  subject (“Release version 8.5.1”) and tags (`8.5.1`).
* All facts are read from blobs of that commit (`git show <commit>:<path>`), never
  from a working tree, so a dirty checkout cannot leak into the analysis.
* AST inventory of each `src/click/*.py`: public functions (with arguments), classes
  (bases, methods, `__init__` parameters), exports of `click/__init__.py`.
* Test inventory: number of `def test_…` per test file.
* Extension points: which documented hooks (`Command.format_options`,
  `Context.invoke`, `Option.get_help_record`, …) exist at the baseline.

## 2. Feature discovery (Module B)

**Sources.**
1. Two stored AI batches (12 candidates) produced before the audit by Groq
   `openai/gpt-oss-120b` from the module inventory (`generated-tasks/discovery-batch*.json`).
2. Task-source specs (`task_sources/*/spec.json`) — the candidates that have a
   reference implementation and feature tests. Each records which AI candidate it
   came from (`origin_candidates`).
3. Live LLM (`TASKFORGE_LLM_PROVIDER=anthropic|groq` + key). Not configured in the
   recorded run; the report says so (`"status": "not_configured"`).

**Deterministic validation** (identical for every source):

| Rule | How it is checked |
|---|---|
| Structured schema | title, problem, existing/proposed behaviour, approach, modules, acceptance criteria, test scenarios, dependencies, novelty must be present |
| Not a bug fix | regex for fix/bug/regression/incorrect/crash/broken/typo in title or proposed behaviour |
| Related to Click | at least one `relevant_modules` entry exists in the baseline inventory |
| No baseline pre-modification | regex on the implementation approach |
| Not already upstream | **executable probes** evaluated on the baseline blobs: `file_absent`, `text_absent`, `symbol_absent`, `init_param_absent` (feature must be absent) or `*_present` (evidence that it already exists → reject) |
| Duplicates | explicit lineage (`origin_candidates`) → `merged`; otherwise token Jaccard ≥ 0.45 with an accepted candidate → rejected |

A candidate without any executable novelty evidence is `needs_probe`, never
`accepted`. Example from the recorded run: “Fallback to multiple environment
variables” is rejected because `envvar: str | cabc.Sequence[str] | None = None`
exists at `src/click/core.py:2348`; “ParamType-specific shell completion” because
`def shell_complete(` exists at `src/click/types.py:224`.

## 3. Reference implementation (Module D)

Reference patches live in `task_sources/<task>/reference.patch` and are plain
`git diff` output against the baseline. For every task the engine:

1. creates a detached worktree at the baseline commit and checks `HEAD`;
2. runs `git apply --check`, then `git apply`;
3. requires every changed path to be under `src/click/` (no test or doc edits);
4. compiles every changed `.py` file;
5. runs `ruff check --no-fix` and `ruff format --check` with Click's own configuration
   (reported, non-blocking). `--no-fix` matters: Click's config sets `fix = true`, which
   earlier let the check silently repair an import-order issue in the retry patch
   instead of reporting it;
6. records added/touched symbols, used later for diversity.

Inside the task image there is no git, so `solution/apply_patch.py` (standard
library, exact-context unified-diff applier, refuses path traversal, all-or-nothing)
applies the same patch. Unit tests show it produces byte-identical trees to `git apply`
for all six reference patches.

**Provenance (honest declaration).** The manpage reference and tests are the
pre-audit, previously validated files, preserved byte-for-byte. The async, retry,
prompt-choice and option-grouping references and feature tests were re-authored on
2026-12-05 with Claude Code (Anthropic) after the audit found the originals broken
(see `AUDIT_REPORT.md`). The custom-help-sections reference/tests are carried over
unchanged and are rejected by the quality gate.

On 2026-12-05 (web-app repair phase) two reference patches were cleaned to Click's ruff
rules without behaviour changes, and both tasks were re-classified and re-validated:
manpage (BOM, import order, two long lines) and retry (import order in
`click/__init__.py`). The previous patches are kept under
`task_sources/<task>/history/reference.pre-cleanup.patch`.

## 4. Test generation and classification (Module E)

* **Feature tests** (`tests/test_outputs.py`) use only the public API (`click.*`,
  `CliRunner`) — no private helpers, no knowledge of the reference implementation.
* **Regression tests** are Click's own suite at the baseline (`/app/tests`, ~2.4k
  test ids after parametrisation, stress tests deselected by Click's own config).
* The classifier runs the package's own `test.sh` in the package's own image,
  `--network none`, twice:
  * baseline: feature tests must all fail (or not even import);
  * oracle (`solve.sh` first): feature tests must all pass.
* `fail_to_pass` = feature tests failing on baseline and passing with the reference.
* `pass_to_pass` = regression tests passing in **both** runs. At validation time the
  untouched-baseline run is copied next to the Harbor evidence
  (`validation/runs/<run>/<task>/baseline_untouched/`) and `taskforge/regression.py`
  compares baseline vs NOP vs Oracle, reporting newly introduced failures separately
  from failures that already exist on the baseline. Tests that already fail
  on the untouched baseline in this image (24 `echo_via_pager` cases that need the
  `less` pager, which `python:3.12-slim` lacks) are excluded automatically and listed
  in the classification report; regression tests the reference breaks are reported
  and block the task.
* Any feature test that already passes on the baseline blocks the task (it does not
  detect the missing feature). This caught a weak option-grouping test during
  development and rejects `custom-help-sections`.

## 5. Quality gate (Module F)

Blocking checks: feature-not-bug-fix, not-existing-upstream (probe evidence),
baseline commit in `task.toml` / `BASELINE.json` / Dockerfile with verified archive,
patch applies, library-files-only, syntax, instruction quality (≥400 chars, ≥3
requirement items, no leakage of test/solution file names, no BOM), tests detect
missing feature (≥3 fail_to_pass, none passing on baseline), reference passes all
feature tests, regression valid (≥1000 pass_to_pass, none broken by reference),
tests meaningful (every test asserts/raises), package structure, `harbor lint`.
Non-blocking: ruff lint/format. Score = passed / evaluated × 100.

## 6. Diversity (Module C)

Five dimensions per pair:

| Dimension | Evidence | Measure |
|---|---|---|
| objective | title + problem + proposed behaviour | TF-IDF cosine |
| behaviour | behaviour keywords + instruction tokens | Jaccard |
| acceptance | acceptance criteria | TF-IDF cosine |
| implementation | (changed file, touched symbol) pairs from the reference patch | Jaccard |
| tests | Click APIs and keyword arguments used by feature tests (AST) | Jaccard |

A pair is *too similar* if the mean > 0.35 or two dimensions > 0.5. Quality-accepted
tasks are ranked (score, fail_to_pass count) and selected greedily, skipping any task
too similar to one already selected, until five are chosen. Titles play no role.
