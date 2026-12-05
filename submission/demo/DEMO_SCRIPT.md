# Demo Script (≈ 8 minutes)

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

Dashboard → **Feature Discovery**:
* 12 AI candidates from Groq `openai/gpt-oss-120b`, 6 task sources.
* Two AI ideas are rejected **by executing probes on the baseline** — env-var fallback
  (`core.py:2348`) and `ParamType.shell_complete` (`types.py:224`) already exist.
* Six raw ideas are `merged` into the task sources they produced.

## 3. Build + quality gate (2 min)

```bash
python -m taskforge build --only click-option-grouping
```

Explain the log: reference checks in a clean worktree → package → Docker classification
with `--network none` (baseline vs reference) → quality gate.
Dashboard → **Task Quality Inspection**: `custom-help-sections` is **rejected**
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
Dashboard → **Harbor Validation** for all five (run id, evidence paths).

## 6. History and honesty (30 s)

**Evaluation Analytics → Validation history** shows the pre-audit runs too, e.g.
`manpage-oracle-final` = 0.0 and the async runs flagged as environment errors —
nothing was rewritten.

## 7. Export (30 s)

```bash
python -m taskforge export
```

Dashboard → **Export Center**: manifest with SHA-256 per file, credential scan passed.
