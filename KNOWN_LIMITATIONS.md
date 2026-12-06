# Known Limitations

Stated plainly so judges can weigh them.

## Task generation (Generate Tasks)

* **Python repositories with a pytest suite only.** Other languages or test runners are not supported; the test-environment step reports a clear reason.
* **Needs a Gemini key.** Without a tested connection, analysis, discovery and generation are refused with the reason. Generation has been tested end to end only against a simulated Gemini endpoint (real SDK, scripted replies; every validation in those tests was a real sandbox run). Real Gemini output quality, free-tier quotas and latency are not verified.
* **Gemini client lifecycle (fixed 2026-12-06).** Up to commit `cffae79` every Gemini call failed with `RuntimeError: Cannot send a request, as the client has been closed`: the SDK client was created as a temporary and garbage-collected before its request, and google-genai (`Client.__del__`, present from 1.39; the Docker image installs 3.7.0) closes its own connection pool when that happens. The tests did not catch it because they injected their own HTTP client, which the SDK never closes. The simulated endpoint is now a real HTTP server on 127.0.0.1 reached through the SDK's own client, and each connection test or job owns one client that it closes when it ends. Remaining limits: a client closed at shutdown while a request is in flight does not abort the socket read; the request ends when Gemini answers or at the timeout and is reported as `client_closed`. The fix was run end to end with google-genai 3.7.0 (the version the image installs, also inside the built image) and 1.30.0 (before `Client.close()` existed); 1.20.0 cannot work at all (no `HttpRetryOptions`, first in 1.21.0), so the requirement is now `>=1.21`. No request to Google itself was made during development.
* **Docker needed for validation.** Under Docker Compose this requires the opt-in `docker-compose.sandbox.yml` (Docker socket in the worker, root-equivalent on the host). Not yet run on Docker Desktop for Windows.
* **Dependencies:** the sandbox installs wheels only (no source builds) for the repository's test requirements; packages without wheels are skipped and listed, and tests that need them will fail at baseline (they are then not used as regression tests).
* **The repository is not pip-installed in the sandbox** (that would run its build code). Its source directory and `src/` are on `PYTHONPATH`, and package metadata is written from `pyproject.toml` (a dynamic version appears as `0+devfactory`). Entry-point scripts and compiled extensions of the repository itself are therefore not available; tests that need them fail at baseline and are not used as regression tests.
* **The sandbox image is `python:3.12-slim`.** Tests that need system programs fail at baseline and are left out of the regression set. Example: on the pallets/click sample, 2410 tests pass and 24 pager tests fail because `less` is not installed.
* **Wrong-solution probes are mechanical** (revert the reference file by file, or one changed region at a time). They show that the tests depend on the change, not that every conceivable wrong solution fails.
* **Duplicate check is lexical** (TF-IDF over title, summary and requirements, plus overlap of changed files), within the workspace only.
* **One repair round** by default (`DEVFACTORY_FACTORY_REPAIRS`); a task that still fails is stored as invalid with its evidence.
* Packages vendor installed dependencies as a tarball when they are at most 150 MB; larger sets fall back to `requirements.txt`, so building such a package needs network.

## Factory scope (built-in Click pipeline)

1. **Reference implementations and feature tests are authored inputs, not generated
   end-to-end by the pipeline.** The factory automates analysis, candidate
   validation, packaging, test classification, quality gating, diversity selection,
   Harbor validation and export. The pre-audit attempt at LLM one-shot patch
   generation (`backend/app/task_generator.py`) produced 0 usable packages
   (`generated-tasks/draft-packages/generation-report.json`); it is kept but not used.
   Four of the five references/tests were written on 2026-12-05 with Claude Code; the
   manpage one is the preserved pre-audit work. The gate does not trust them: every one
   is executed against the baseline and the reference before acceptance.
2. **Novelty probes for AI candidates are hand-curated** (`discovery_review.json`),
   but they are executed against the baseline blobs — a probe can only reject or
   support a candidate with evidence it finds in the code. Candidates without a probe
   stay `needs_probe` (one in the recorded run: i18n helpers).
3. **Live LLM discovery has never succeeded in a recorded run**: no Groq or Anthropic
   key was available in the build environment. The provider layer
   (`taskforge/llm.py`) and its connection test are implemented, and the
   missing-key and invalid-key paths are covered by tests. The dashboard's
   *Test connection* reports `missing_credentials` in the recorded environment
   (`output/ai_provider_tests.jsonl`). Every recorded discovery report says
   `live_llm_used: false` (stored-batch replay).
4. Similarity is lexical/structural (TF-IDF, Jaccard on symbols and tested APIs), not
   embedding-based. Thresholds (mean 0.35, dimension 0.5) are judgement calls.
5. Three accepted AI candidates (command aliases, config-file loader, progress-bar
   styles) have no reference/tests and are therefore not packaged.

## Validation environment

6. The recorded Harbor runs were executed in a Linux cloud container (Docker 29.9,
   Compose 5.7, Harbor 0.25.0), using `mirror.gcr.io` as a Docker Hub mirror for the
   pinned base image. **Nothing has been run on Windows.** The PowerShell scripts
   (`scripts/*.ps1`) and the Windows steps in INSTALLATION_GUIDE.md were written but
   not executed, because no Windows machine was available and installing PowerShell
   in the container was not permitted.
7. 24 Click regression cases (`tests/test_utils/test_echo_via_pager.py`) fail on the
   **untouched baseline** inside `python:3.12-slim` because the `less` pager is not
   installed (no network for apt in the offline build). They are excluded from
   `pass_to_pass` automatically and listed in each classification report. 24 tests
   are skipped by Click itself and 31 000 stress iterations are deselected by Click's
   own pytest config (`-m 'not stress'`).
8. `--no-delete` (as required) leaves Harbor containers/images behind; clean with
   `docker system prune` after validation.
9. Each run was executed once (`-k 1`). Flakiness was not measured beyond the
   classifier run + Harbor run agreeing.
10. Task images pin the base image by digest and vendor wheels; building still needs
    to pull that image once.

## Tasks

11. **Manpage task**: it has 5 feature tests, fewer than the other tasks. The
    original reference (a UTF-8 BOM at the start of `manpage.py`, a combined import,
    lines over 88 characters) was cleaned up in this repair so that `ruff check --no-fix`
    passes. The original is kept at
    `task_sources/click-manpage-generation/history/reference.pre-cleanup.patch`, and the
    task was validated again (run `20261205T142757Z`). The tests were not changed.
12. **Prompt-choice task**: the original AI idea asked for arrow-key navigation; it was
    dropped because it cannot be tested headlessly. The task is a numbered menu.
13. Agents may legitimately implement features in ways the hidden tests do not expect
    where the instruction allows freedom; instructions were written to pin every
    behaviour the tests check (formats, error types, ordering).

## Repository hygiene

14. `generated-tasks/` (pre-audit packages), `click-test/` and `click-manpage-work/`
    are kept for history; the authoritative packages are in
    `click-task-factory/harbor-tasks/` and `submission/generated_tasks/`.
15. The root `baseline-evidence.txt` references commit `08b803cf…` (not the baseline);
    it is kept unchanged and superseded by `output/repository_analysis.json`.
16. Pushing from the cloud session to GitHub was not possible: the Claude GitHub App has no
    access to the repository. The work is delivered as a git bundle; see FINAL_REPORT.md.
17. **Not deployed publicly.** The container image is built and checked locally
    (DEPLOYMENT.md §5), but no hosting credentials were available. Vercel-style
    serverless hosting cannot run the Docker/Harbor stages at all.
18. The legacy pre-audit backend modules (`backend/app/discovery.py`, `verification.py`, …)
    still start with a UTF-8 BOM and are kept unchanged. Python ignores the BOM.
19. The containerised Harbor worker is not offered: Harbor needs the host Docker socket
    plus the Compose v2 plugin inside the container, and that combination was not built
    or tested. Validation runs on a host install.
