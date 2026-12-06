# Demo Script

## Part A: DEVFACTORY web app, judge path (≈ 8 minutes)

Everything shown comes from the server's records: counts from the database, checks from sandbox runs. Nothing is typed in or pre-recorded.

**Before the demo** (5 minutes, once): `.env` with `DEVFACTORY_DEMO_MODE=1`, `DEVFACTORY_DEMO_ALLOW_PRODUCTION=1`, `TASKFORGE_API_TOKEN`, `TASKFORGE_SECRET_KEY`; then `docker compose -f docker-compose.yml -f docker-compose.sandbox.yml up -d --build`. Open http://localhost:8000/app → Settings → AI providers → add the Gemini key → *Test connection*. Optionally import the sample and run the test-environment step once, so the Docker image and the repository's test dependencies are cached.

1. **Product page (30 s).** http://localhost:8000/: what a task contains and how validity is decided. *Open Workspace* signs in as the local demo user (localhost only).
2. **Overview (30 s).** Real counts, the demo path and readiness: test sandbox (reported by the worker) and Gemini.
3. **Repositories (1 min).** *Try sample repository* imports pallets/click at a pinned commit: clone and indexing progress; errors are shown as they happen.
4. **Generate Tasks (3 min).** Start a session at the pinned commit. Step 2 runs the existing suite in the sandbox (no network, non-root, read-only, limits) and becomes the regression set. Step 3 analyses with Gemini (evidence-checked). Step 4 discovers candidates, each citing real files; mention that near-duplicates are dropped and that a person can add their own. Select 2–3 and generate. While it runs, the activity log shows each sandbox run as it happens.
5. **Task detail (2 min).** Problem, requirements, acceptance criteria mapped to tests, and the 7 checks with evidence: NOP (feature tests fail before), Oracle (pass with the reference), regression, repeat run, wrong-solution probes, duplicate check. Open a sandbox run's log. If a task needed a repair round, show the rejected first attempt in *Validation history*: that is a real failed run, kept as evidence. *Re-run validation* repeats every check from the stored sources on a fresh copy of the commit.
6. **Task Library and Validation (30 s).** Search and filters; every sandbox run in the workspace with its evidence file.
7. **Evidence & Exports (30 s).** Download a Harbor package (`.zip`), JSON and Markdown evidence, or everything at once.

If Gemini is not configured or out of quota, the UI says so and nothing is invented: show steps 1–3 and the built-in Click tasks (*Task Library → Register built-in Click tasks*) with their recorded Harbor runs instead.

## Part B: TaskForge pipeline on Click, command line (≈ 8 minutes)

Everything shown is produced live or read from files the pipeline wrote; no number is typed in.

## 0. Setup (before the demo)

```bash
cd click-task-factory && source .venv/bin/activate
docker info > /dev/null && harbor --version
```

Optional: run `./run_demo.sh` once beforehand (≈ 20 min, mostly Harbor runs) so the
dashboard has a fresh validation run; the live part below can then focus on one task.

## 1. Problem and baseline (1 min)

```bash
python -m taskforge analyze
```

Point at: commit `cf19179e…` verified, “Release version 8.5.1”, 17 modules, test count.
Dashboard → **Repository Analysis**: modules, extension points, test distribution.

## 2. Discovery with evidence (1.5 min)

```bash
python -m taskforge discover
```

Dashboard → **AI Feature Discovery**:
* 12 AI candidates from Groq `openai/gpt-oss-120b`, 6 task sources.
* Two AI ideas are rejected **by executing probes on the baseline** — env-var fallback
  (`core.py:2348`) and `ParamType.shell_complete` (`types.py:224`) already exist.
* Six raw ideas are `merged` into the task sources they produced.
* The provider table shows whether a Groq key is configured on the server; *Test
  connection* makes one real request and shows the actual result (in the recorded
  environment: `missing_credentials`). The report header says whether the candidates
  came from a live LLM call or from stored-batch replay.
* *Approve / Needs changes / Reject* records a human review next to the automated status.

## 3. Build + quality gate (2 min)

```bash
python -m taskforge build --only click-option-grouping
```

Explain the log: reference checks in a clean worktree → package → Docker classification
with `--network none` (baseline vs reference) → quality gate.
Dashboard → **Quality & Diversity**: `custom-help-sections` is **rejected**
(one feature test passes on the baseline, the reference fails seven) — the gate works on
executed evidence, not on claims.

## 4. Diversity (1 min)

```bash
python -m taskforge diversity
```

Dashboard → **Evaluation Analytics** heat-map: five dimensions; the highest selected
pair stays far below the threshold. Titles are not used.

## 5. Harbor validation (2 min)

Live, one task:

```bash
harbor lint harbor-tasks/click-retry-decorator
harbor run -p harbor-tasks/click-retry-decorator -a nop    -k 1 -o /tmp/demo-nop    --no-delete -y
harbor run -p harbor-tasks/click-retry-decorator -a oracle -k 1 -o /tmp/demo-oracle --no-delete -y
cat /tmp/demo-oracle/*/*/verifier/grading.json
```

Show `grading.json`: fail_to_pass N/N, pass_to_pass ~2410/2410, reward 1.
Dashboard → **Harbor Validation** for all five (run id, live Docker/Harbor status, NOP/Oracle
logs). **Quality & Diversity → Baseline regression** shows untouched baseline vs NOP vs
Oracle: the 24 `echo_via_pager` failures exist on the baseline and no run adds a failure.

## 6. History and honesty (30 s)

**Evaluation Analytics → Validation history** shows the pre-audit runs too, e.g.
`manpage-oracle-final` = 0.0 and the async runs flagged as environment errors —
nothing was rewritten.

## 7. Export (30 s)

```bash
python -m taskforge export
```

Dashboard → **Export Center**: manifest with SHA-256 per file (each tied to its task and
validation run), credential scan result, *Download submission.zip*.

## 8. Web app operations (optional, 1 min)

**Task Factory**: start a stage, watch the live log, show the persisted job history (it
survives a server restart; a job interrupted by a restart can be retried). On a phone-width
window the navigation collapses into a drawer.
