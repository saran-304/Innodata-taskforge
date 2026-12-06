"""Task factory for imported repositories: Gemini proposes, the server validates.

Workflow of a task-generation session (an ``AgentSession`` with ``purpose="factory"``):

    1  repository + starting commit (indexed)            -> session created
    2  analyse the repository (Gemini, read-only tools)    -> agent.analyse (shared with the AI Engineer)
    3  test environment: run the existing suite            -> factory.baseline (Docker sandbox)
    4  discover task candidates (Gemini, read-only tools)  -> factory.discover
    5  a person selects candidates                         -> API
    6  generate: specification, reference implementation and one new feature-test file
       in an isolated clone (Gemini, write tools)          -> factory.generate
    7  static checks: files, syntax, spec completeness, acceptance criterion -> test mapping
    8  NOP: the feature tests fail on the starting commit                        (sandbox)
    9  Oracle + regression: with the reference, every feature test passes, twice,
       and every test that passed on the starting commit still passes            (sandbox)
   10  wrong solutions: partial references (a file or a change reverted) must fail
       a feature test; near-duplicate check against the repository's other tasks
   11  Harbor-format package + JSON/Markdown evidence                            -> factory_package

Every verdict in steps 7-11 comes from the server's own runs. The model's description of its work is
never used as evidence, and the model cannot mark its own task valid. A failed check can go back to the
model once (``DEVFACTORY_FACTORY_REPAIRS``) with the server's report; the checks themselves never change.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

from sqlalchemy import select

from app.saas import agent, agent_tools, gitsafe, sandbox
from app.saas import config as cfg
from app.saas.agent import AgentError, Ctx, resolve_provider
from app.saas.agent_tools import Toolbox, ToolError, WorkView
from app.saas.db import session_scope
from app.saas.jobs import JobCancelled, handler
from app.saas.models import AgentSession, CodingTask, ConnectedRepository, Job, ValidationResult, ValidationRun

FACTORY_TURNS = {"discover": 12, "generate": 40, "repair": 24}
CATEGORIES = ("feature", "bugfix", "enhancement", "validation", "error-handling", "api", "refactor", "performance")
DIFFICULTY = ("easy", "medium", "hard")
MIN_FEATURE_TESTS = 3
MAX_PROBES = 4
DUPLICATE_TEXT = 0.80          # TF-IDF cosine at or above this: duplicate
DUPLICATE_TEXT_WITH_FILES = 0.60  # ... or this much text similarity and the same files
DUPLICATE_FILES = 0.75
DEP_FILES = set(sandbox.REQ_FILES) | {"pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "Pipfile.lock",
                                      "poetry.lock", "tox.ini", "noxfile.py", "pytest.ini", ".coveragerc"}
GATES = ("static", "nop", "oracle", "regression", "deterministic", "wrong_solutions", "duplicate")
GATE_LABELS = {
    "static": "Static checks and acceptance-criterion mapping",
    "nop": "Feature tests fail on the starting commit (NOP)",
    "oracle": "Feature tests pass with the reference implementation (Oracle)",
    "regression": "No regressions: tests that passed before still pass",
    "deterministic": "Feature tests pass again on a second run",
    "wrong_solutions": "Partial or wrong solutions are rejected",
    "duplicate": "Not a near-duplicate of another task",
}


def max_repairs() -> int:
    return max(0, min(3, int(os.environ.get("DEVFACTORY_FACTORY_REPAIRS", "1"))))


def factory_root(session_id: int) -> Path:
    return (cfg.CONFIG.data_dir / "factory" / str(session_id)).resolve()


def is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    parts = path.split("/")[:-1]
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py") or name == "conftest.py" \
        or any(p in ("tests", "test", "testing") for p in parts)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:60].rstrip("-") or "task")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _register_generated_task(db, session_id: int, task_slug: str, validation_run_id: int, spec: dict) -> int | None:
    """Auto-register a validated generated task to the CodingTask table for visibility in Task Library."""
    from app.saas.models import CodingTask

    session = db.get(AgentSession, session_id)
    if not session or session.purpose != "factory":
        return None

    # Check if already registered
    existing = db.scalar(select(CodingTask).where(
        CodingTask.workspace_id == session.workspace_id,
        CodingTask.slug == task_slug,
        CodingTask.source == "generated"
    ))
    if existing:
        return existing.id

    # Create CodingTask record
    task = CodingTask(
        workspace_id=session.workspace_id,
        repository_id=session.repository_id,
        base_commit=session.base_commit,
        slug=task_slug,
        title=spec.get("title", task_slug.replace("-", " ").title()),
        source="generated",
        validation_run_id=validation_run_id,
        status="valid",
        spec=spec,
        created_at=_now(),
        updated_at=_now()
    )
    db.add(task)
    db.flush()
    return task.id


def migrate_legacy_tasks(db, workspace_id: int, legacy_output_dir: Path, log) -> dict:
    """Migrate legacy Click factory tasks to the database."""
    from app.saas.models import CodingTask, ValidationRun

    validation_report = legacy_output_dir / "validation_report.json"
    if not validation_report.exists():
        log("No legacy validation report found")
        return {"migrated": 0, "reason": "no_validation_report"}

    try:
        report = json.loads(validation_report.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        log(f"Failed to read legacy validation report: {exc}")
        return {"migrated": 0, "reason": "invalid_report"}

    migrated = 0
    click_baseline = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"

    for slug, task_data in report.get("tasks", {}).items():
        # Check if already migrated
        existing = db.scalar(select(CodingTask).where(
            CodingTask.workspace_id == workspace_id,
            CodingTask.slug == slug,
            CodingTask.source == "legacy_click"
        ))
        if existing:
            continue

        # Create CodingTask
        task = CodingTask(
            workspace_id=workspace_id,
            repository_id=None,  # Legacy tasks don't have repo tracking
            base_commit=click_baseline,
            slug=slug,
            title=slug.replace("-", " ").title(),
            source="legacy_click",
            status="valid",
            metadata={
                "nop_score": task_data.get("nop", {}).get("reward", 0),
                "oracle_score": task_data.get("oracle", {}).get("reward", 0),
                "run_id": task_data.get("run_id"),
                "legacy": True
            },
            created_at=_now(),
            updated_at=_now()
        )
        db.add(task)
        db.flush()  # Get task.id

        # Create ValidationRun if evidence exists
        run_id = task_data.get("run_id")
        if run_id:
            vrun = ValidationRun(
                workspace_id=workspace_id,
                task_id=task.id,
                run_id=run_id,
                status="completed",
                started_at=_now(),
                completed_at=_now(),
                evidence_path=f"legacy/evidence/{run_id}/{slug}",
                metadata={"legacy": True, "source": "click_factory"}
            )
            db.add(vrun)

        migrated += 1

    db.commit()
    log(f"Migrated {migrated} legacy tasks")
    return {"migrated": migrated}


# ------------------------------------------------------------------ tool schemas

S, I = agent_tools.S, agent_tools.I
_obj = agent_tools._obj
CANDIDATE = _obj({
    "title": S, "category": {"type": "string", "enum": list(CATEGORIES)},
    "summary": {"type": "string", "description": "what the solver must build or fix, in two to four sentences"},
    "motivation": {"type": "string", "description": "why this is a realistic change for this project"},
    "testability": {"type": "string", "description": "how pytest tests can check it deterministically, without network"},
    "difficulty": {"type": "string", "enum": list(DIFFICULTY)},
    "evidence": agent_tools.EVIDENCE},
    ["title", "category", "summary", "motivation", "testability", "difficulty", "evidence"])
TASK_SPEC = _obj({
    "title": S,
    "problem_statement": {"type": "string", "description": "what is missing or wrong and what the solver must do; "
                          "written for a developer who has not seen your implementation or your tests"},
    "requirements": {"type": "array", "items": S},
    "acceptance_criteria": {"type": "array", "items": _obj({
        "id": {"type": "string", "description": "AC1, AC2, ..."}, "text": S,
        "tests": {"type": "array", "items": S, "description": "names of the test functions in the feature-test file "
                                                              "that check this criterion"}},
        ["id", "text", "tests"])},
    "constraints": {"type": "array", "items": S},
    "expected_behavior": S,
    "interface": {"type": "string", "description": "public names and signatures the tests use (so the task is solvable "
                                                   "without seeing the tests)"},
    "feature_test_file": {"type": "string", "description": "path of the ONE new test file you created"},
    "difficulty": {"type": "string", "enum": list(DIFFICULTY)},
    "category": {"type": "string", "enum": list(CATEGORIES)},
    "tags": {"type": "array", "items": S}},
    ["title", "problem_statement", "requirements", "acceptance_criteria", "expected_behavior", "interface",
     "feature_test_file", "difficulty", "category"])
FACTORY_SUBMIT = {
    "submit_task_candidates": ("Finish discovery with 3–8 varied coding-task candidates for this repository.", _obj({
        "candidates": {"type": "array", "items": CANDIDATE}}, ["candidates"])),
    "submit_task": ("Finish the task: the reference implementation and the feature-test file are written in the work "
                    "tree; describe the task. The server then validates everything itself.", TASK_SPEC),
}
agent_tools.SUBMIT_TOOLS.update(FACTORY_SUBMIT)


# ------------------------------------------------------------------ discovery


def _text(v, limit: int) -> str:
    return str(v or "").strip()[:limit]


def _similar(a: str, others: list[str]) -> float:
    from taskforge.similarity import tfidf_cosine_matrix

    if not others:
        return 0.0
    m = tfidf_cosine_matrix([a] + others)
    return max(m[0][1:])


def validate_candidates(base, payload: dict, existing: list[str]) -> tuple[list[dict], dict]:
    out, dropped = [], []
    for c in payload.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        ev, bad = agent_tools.check_evidence(base, c.get("evidence"))
        item = {"title": _text(c.get("title"), 200),
                "category": c.get("category") if c.get("category") in CATEGORIES else "feature",
                "summary": _text(c.get("summary"), 2000), "motivation": _text(c.get("motivation"), 1500),
                "testability": _text(c.get("testability"), 1500),
                "difficulty": c.get("difficulty") if c.get("difficulty") in DIFFICULTY else "medium", "evidence": ev}
        if not (ev and item["title"] and item["summary"] and item["testability"]):
            dropped.append({"title": item["title"], "reason": "missing title, summary, testability or evidence"
                            + (f" (unknown paths: {', '.join(bad[:3])})" if bad else "")})
            continue
        doc = f"{item['title']} {item['summary']}"
        sim = _similar(doc, [f"{o['title']} {o['summary']}" for o in out] + existing)
        if sim >= 0.75:
            dropped.append({"title": item["title"], "reason": f"near-duplicate of another candidate or task ({sim:.2f})"})
            continue
        out.append(item)
    if not out:
        raise ToolError("no candidate was accepted: " + json.dumps(dropped)[:600])
    for n, c in enumerate(out[:8], 1):
        c["id"] = f"c{n}"
    cats = {c["category"] for c in out}
    return out[:8], {"dropped": dropped[:10], "categories": sorted(cats)}


def _existing_texts(db, repository_id: int, exclude_id: int | None = None) -> list[tuple[int, str, str, list[str]]]:
    rows = db.scalars(select(CodingTask).where(CodingTask.repository_id == repository_id)).all()
    out = []
    for t in rows:
        if t.id == exclude_id:
            continue
        spec = t.spec or {}
        text = " ".join([t.title, str(spec.get("problem_statement") or spec.get("description") or ""),
                         " ".join(map(str, spec.get("requirements") or []))])
        files = [f.get("path") if isinstance(f, dict) else str(f) for f in (spec.get("reference_files") or [])]
        out.append((t.id, t.slug, text, files))
    return out


@handler("factory.discover")
def discover(job: Job, log) -> dict:
    ctx = Ctx(job, log)
    ctx.require_stage("analysed", "discovered")
    with session_scope() as db:
        s = ctx.session(db)
        base = ctx.base_view(db)
        existing = [t[2] for t in _existing_texts(db, ctx.repository_id)]
        env = (s.tests or {}).get("baseline", {})
        box = Toolbox(base, base, ctx.summary, log=log)
        prompt = (
            f"Repository {ctx.full_name} at commit {ctx.base[:12]}.\n\n"
            f"Earlier analysis:\n{str((s.analysis or {}).get('summary', ''))[:3000]}\n\n"
            f"Test environment: {env.get('status', 'unknown')}, {env.get('test_count', '?')} existing tests run with "
            "pytest from the repository root.\n\n"
            "Propose coding tasks for evaluating AI coding systems on THIS repository. Each task is a realistic change "
            "a maintainer could ask for: a missing feature, a bug fix, input validation, error handling or an API "
            "improvement that fits the project's purpose. Each must be:\n"
            "- solvable in this repository's own language and style by changing a few source files;\n"
            "- checkable by deterministic pytest tests that fail before the change and pass after it, without network, "
            "sleeps, randomness or external services;\n"
            "- independent of the other candidates (different behaviour, different code areas, different categories "
            "where possible) and not already implemented — check with the tools;\n"
            "- described without referring to tests that do not exist yet.\n"
            + (f"Avoid duplicating these existing tasks: {json.dumps([e[:120] for e in existing[:20]])}\n" if existing else "")
            + "Inspect the code first (read_file, search_code, find_symbol). Finish with submit_task_candidates (3–8).")
        stats: dict = {}

        def finish(args):
            out, st = validate_candidates(base, args, existing)
            stats.update(st)
            return out

        _n, candidates = ctx.run.loop(box, prompt, list(agent_tools.READ_TOOLS), {"submit_task_candidates": finish},
                                      max_turns=FACTORY_TURNS["discover"])
    with session_scope() as db:
        s = ctx.session(db)
        s.suggestions, s.stage = candidates, "discovered"
    ctx.run.step("stage", "system", f"{len(candidates)} task candidate(s) proposed; a person selects which to generate",
                 {"stage": "discovered", **stats})
    return {"session_id": ctx.session_id, "candidates": len(candidates), **stats}


# ------------------------------------------------------------------ test environment (baseline)


def export_tree(git_dir: Path, sha: str, dest: Path) -> Path:
    """The files of a commit (git archive, no .git), extracted with the tarfile data filter."""
    if (dest / ".devfactory-tree").is_file():
        return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    data = gitsafe.run_git(["archive", "--format=tar", sha], git_dir=git_dir, timeout=600).stdout
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
        tf.extractall(dest, filter="data")
    (dest / ".devfactory-tree").write_text(sha)
    return dest


def _outcomes(run: dict) -> dict[str, str]:
    return {t["nodeid"]: t["outcome"] for t in run.get("tests") or []}


def run_summary(run: dict, *, keep_output: int = 12000) -> dict:
    keys = ("status", "reason", "exit_code", "counts", "command", "selectors", "duration_s", "image", "limits", "network")
    out = {k: run.get(k) for k in keys}
    out["output_tail"] = (run.get("output") or "")[-keep_output:]
    out["install"] = {k: (run.get("install") or {}).get(k) for k in ("status", "failed", "requirements")}
    return out


@handler("factory.baseline")
def baseline(job: Job, log) -> dict:
    """Step 2: run the existing suite at the starting commit. Needs Docker, not Gemini."""
    sid = int((job.params or {}).get("session_id") or 0)
    with session_scope() as db:
        s = db.get(AgentSession, sid)
        if s is None or s.purpose != "factory" or s.workspace_id != job.workspace_id:
            raise AgentError("task-generation session not found")
        repo = db.get(ConnectedRepository, s.repository_id)
        git_dir, base = agent.git_dir_of(repo), s.base_commit

    def note(kind: str, content: str, data: dict | None = None) -> None:
        agent.record(sid, kind, "system", content, data, job_id=job.id)

    root = factory_root(sid)
    ok, why = sandbox.available()
    if not ok:
        note("error", f"the test sandbox is not available: {why}")
        raise AgentError(f"the test sandbox is not available: {why}. Tasks cannot be validated without it "
                         "(see INSTALLATION_GUIDE.md: Docker access for the worker)")
    tree = export_tree(git_dir, base, root / "base")
    info = sandbox.detect(tree)
    if info["runner"] != "pytest":
        note("error", f"unsupported repository: {info.get('reason')}")
        raise AgentError(f"unsupported repository for task generation: {info.get('reason')} (Python/pytest only)")
    note("test", f"running the existing test suite at {base[:12]} in the sandbox (network disabled)")
    r = sandbox.run_tests(tree, root / "scratch", None, log)
    outcomes = _outcomes(r)
    passed = sorted(k for k, v in outcomes.items() if v == "passed")
    usable = r["status"] in ("passed", "failed") and len(passed) > 0
    summary = {**run_summary(r), "test_count": len(outcomes), "passed": passed,
               "not_passing": sorted(k for k, v in outcomes.items() if v != "passed"), "ran_at": _now(),
               "requirements": info["requirements"], "usable": usable}
    with session_scope() as db:
        s = db.get(AgentSession, sid)
        s.tests = {**(s.tests or {}), "baseline": summary}
        if usable and s.stage == "new":
            s.stage = "environment"
    msg = (f"existing suite: {r['status']} — {len(passed)} passing, {len(summary['not_passing'])} not passing"
           + ("" if usable else f". Tasks cannot be generated: {r.get('reason') or 'no passing tests at the starting commit'}"))
    note("test", msg, {"status": r["status"], "counts": r.get("counts"), "usable": usable})
    if not usable:
        raise AgentError(msg)
    return {"status": r["status"], "passed": len(passed), "test_count": len(outcomes)}


# ------------------------------------------------------------------ generation


def isolated_clone(git_dir: Path, base: str, work: Path, branch: str) -> Path:
    """A separate clone of the pinned commit (objects copied, no link back to the mirror)."""
    if (work / ".git").is_dir():
        shutil.rmtree(work)
    if not gitsafe.REF_RE.match(branch) or not branch.startswith("devfactory/task-"):
        raise AgentError(f"refusing branch {branch!r}")
    work.mkdir(parents=True)
    gitsafe.run_git(["init", "-q", str(work)])
    alt = work / ".git" / "objects" / "info" / "alternates"
    alt.write_text(str((git_dir / "objects").resolve()) + "\n")
    agent._git(work, "update-ref", f"refs/heads/{branch}", base)
    agent._git(work, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    agent._git(work, "reset", "-q", "--hard", base)
    agent._git(work, "repack", "-a", "-d", "-q")
    alt.unlink()
    return work


def test_names(source: str) -> list[str]:
    """Test function names pytest would collect from a file (module level and Test* classes)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    names = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test"):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            names += [f"{node.name}::{n.name}" for n in node.body
                      if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name.startswith("test")]
    return names


def split_change(work: Path, base: str, test_file: str) -> dict:
    """Server-side view of what the model changed: reference files, the feature-test file, and violations."""
    change = agent.compute_change(work, base)
    problems, reference = [], {}
    test_file = str(test_file or "").strip().lstrip("/")
    feature = None
    for f in change["files"]:
        path, status = f["path"], f.get("status", "M")
        if status in ("D", "R", "C"):
            problems.append(f"{path}: deleting, renaming or copying files is not allowed in a task")
            continue
        data = (work / path).read_bytes() if (work / path).is_file() else b""
        if path == test_file:
            if status != "A":
                problems.append(f"{path} must be a NEW test file (it exists at the starting commit)")
            feature = data
        elif is_test_path(path):
            problems.append(f"{path}: existing tests and test helpers must not change; put every feature test in "
                            f"the one new file {test_file or 'tests/test_<feature>.py'}")
        elif path.rsplit("/", 1)[-1] in DEP_FILES or path in DEP_FILES:
            problems.append(f"{path}: dependency and tool configuration files must not change (the environment is "
                            "fixed at the starting commit)")
        elif any(path.startswith(d) for d in agent_tools.WRITE_DENY) or agent_tools.is_secret(path):
            problems.append(f"{path} is a protected path")
        else:
            reference[path] = {"data": data, "status": status}
    if feature is None:
        problems.append(f"the feature-test file {test_file or '(none given)'} was not created in the work tree")
    elif not test_file.endswith(".py") or not test_file.rsplit("/", 1)[-1].startswith("test_"):
        problems.append("the feature-test file must be named test_<something>.py")
    if not reference:
        problems.append("there is no reference implementation: change at least one source file (not a test)")
    return {"change": change, "reference": reference, "feature_path": test_file, "feature": feature, "problems": problems}


def check_spec(spec: dict, feature_src: str) -> tuple[dict, list[str]]:
    """Normalise the model's specification and check it against the feature-test file."""
    problems = []
    names = test_names(feature_src)
    short = {n.split("::")[-1] for n in names} | set(names)
    acs = []
    for n, a in enumerate(spec.get("acceptance_criteria") or [], 1):
        if not isinstance(a, dict) or not _text(a.get("text"), 600):
            continue
        tests = [str(t).split("::")[-1].strip() for t in a.get("tests") or [] if str(t).strip()]
        unknown = [t for t in tests if t not in short]
        if not tests:
            problems.append(f"acceptance criterion {a.get('id') or n} is not mapped to any test")
        if unknown:
            problems.append(f"acceptance criterion {a.get('id') or n} names tests that are not in the feature-test file: "
                            + ", ".join(unknown[:5]))
        acs.append({"id": _text(a.get("id"), 10) or f"AC{n}", "text": _text(a.get("text"), 600),
                    "tests": [t for t in tests if t in short]})
    out = {"title": _text(spec.get("title"), 200), "problem_statement": _text(spec.get("problem_statement"), 6000),
           "requirements": [_text(r, 600) for r in spec.get("requirements") or [] if _text(r, 600)][:20],
           "acceptance_criteria": acs[:20],
           "constraints": [_text(r, 600) for r in spec.get("constraints") or [] if _text(r, 600)][:15],
           "expected_behavior": _text(spec.get("expected_behavior"), 4000), "interface": _text(spec.get("interface"), 4000),
           "difficulty": spec.get("difficulty") if spec.get("difficulty") in DIFFICULTY else "medium",
           "category": spec.get("category") if spec.get("category") in CATEGORIES else "feature",
           "tags": sorted({_text(t, 40).lower() for t in spec.get("tags") or [] if _text(t, 40)})[:12],
           "feature_test_file": _text(spec.get("feature_test_file"), 300)}
    if len(out["title"]) < 5:
        problems.append("title is too short")
    if len(out["problem_statement"]) < 80:
        problems.append("problem_statement must explain the task (at least 80 characters)")
    if len(out["requirements"]) < 2:
        problems.append("give at least 2 requirements")
    if len(acs) < 2:
        problems.append("give at least 2 acceptance criteria")
    if len(names) < MIN_FEATURE_TESTS:
        problems.append(f"the feature-test file must contain at least {MIN_FEATURE_TESTS} test functions "
                        f"(found {len(names)})")
    mapped = {t for a in acs for t in a["tests"]}
    unmapped = [n for n in names if n.split("::")[-1] not in mapped]
    out["unmapped_tests"] = unmapped
    return out, problems


def static_checks(split: dict, spec: dict) -> dict:
    problems = list(split["problems"])
    syntax = []
    for path, f in split["reference"].items():
        if path.endswith(".py"):
            try:
                ast.parse(f["data"].decode("utf-8"))
            except (SyntaxError, UnicodeDecodeError) as exc:
                syntax.append(f"{path}: {exc}")
    feature_src = (split["feature"] or b"").decode("utf-8", "replace")
    try:
        ast.parse(feature_src)
    except SyntaxError as exc:
        syntax.append(f"{split['feature_path']}: {exc}")
    problems += syntax
    norm, spec_problems = check_spec(spec, feature_src)
    problems += spec_problems
    return {"passed": not problems, "problems": problems, "spec": norm, "test_names": test_names(feature_src),
            "warnings": [f"test {t} is not mapped to an acceptance criterion" for t in norm["unmapped_tests"]]}


# ------------------------------------------------------------------ wrong-solution probes


def _semantic(src: str) -> str | None:
    """AST dump without docstrings, or None if the source does not parse."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    return ast.dump(tree)


def probes(base_tree: Path, reference: dict[str, dict]) -> list[dict]:
    """Partial solutions: the reference with one file, or one changed region of a file, reverted.

    Only probes that change behaviour are kept (the AST differs from the reference once docstrings are
    ignored, and the file still parses). A good task rejects them: at least one feature test fails."""
    out, seen = [], set()
    ref_text = {p: f["data"].decode("utf-8", "replace") for p, f in reference.items()}
    if len(reference) > 1:
        for path in sorted(reference, key=lambda p: -len(reference[p]["data"])):
            overlay = {p: f["data"] for p, f in reference.items() if p != path}
            out.append({"id": f"revert-file:{path}", "description": f"reference without its change to {path}",
                        "overlay": overlay})
    for path, f in reference.items():
        if not path.endswith(".py"):
            continue
        new = ref_text[path].splitlines(keepends=True)
        old_file = base_tree / path
        old = old_file.read_text("utf-8", "replace").splitlines(keepends=True) if f["status"] != "A" and old_file.is_file() else []
        if not old:
            continue
        ref_sem = _semantic(ref_text[path])
        ops = [op for op in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes() if op[0] != "equal"]
        if len(ops) < 2 and len(reference) > 1:
            continue  # the file-level probe already covers a single region
        ranked = sorted(ops, key=lambda op: -((op[2] - op[1]) + (op[4] - op[3])))
        for tag, i1, i2, j1, j2 in ranked:
            text = "".join(new[:j1] + old[i1:i2] + new[j2:])
            sem = _semantic(text)
            if sem is None or sem == ref_sem:
                continue
            key = hashlib.sha256(f"{path}\0{text}".encode()).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            overlay = {p: d["data"] for p, d in reference.items()}
            overlay[path] = text.encode()
            out.append({"id": f"revert-region:{path}:{j1 + 1}-{j2}",
                        "description": f"reference with lines {j1 + 1}–{j2} of {path} reverted to the starting commit",
                        "overlay": overlay})
    file_level = [p for p in out if p["id"].startswith("revert-file")]
    regions = [p for p in out if not p["id"].startswith("revert-file")]
    return (file_level[:2] + regions)[:MAX_PROBES]


# ------------------------------------------------------------------ validation (server-side, deterministic)


def validate(base_tree: Path, scratch: Path, baseline_run: dict, reference: dict[str, dict], feature_path: str,
             feature: bytes, spec_check: dict, others: list[tuple], log, step=None) -> dict:
    """Run every gate. Returns the full report; ``valid`` is True only if every gate passed."""
    step = step or (lambda *_a, **_k: None)
    t0 = time.time()
    gates: dict[str, dict] = {g: {"status": "not_run"} for g in GATES}
    runs: dict[str, dict] = {}
    ref_overlay = {p: f["data"] for p, f in reference.items()}
    gates["static"] = {"status": "passed" if spec_check["passed"] else "failed", "problems": spec_check["problems"],
                       "warnings": spec_check["warnings"]}
    step("static", gates["static"])
    names = spec_check["test_names"]

    def feature_ids(outcomes: dict) -> dict:
        return {k: v for k, v in outcomes.items() if k.split("::")[0] == feature_path}

    def stop(reason: str):
        return finish(reason)

    def finish(reason: str = ""):
        valid = all(gates[g]["status"] in ("passed", "not_applicable") for g in GATES)
        return {"valid": valid, "gates": gates, "runs": runs, "reason": reason, "duration_s": round(time.time() - t0, 1),
                "validated_at": _now(), "gate_labels": GATE_LABELS}

    if not spec_check["passed"]:
        return stop("static checks failed")
    if not baseline_run.get("usable"):
        gates["regression"] = {"status": "error", "reason": "no usable baseline run"}
        return stop("the starting commit has no usable test run")

    # 8. NOP: feature tests on the starting commit
    nop = sandbox.run_tests(base_tree, scratch, [feature_path], log, extra_files={feature_path: feature})
    runs["nop"] = run_summary(nop)
    fo = feature_ids(_outcomes(nop))
    passed_at_base = sorted(k for k, v in fo.items() if v == "passed")
    if nop["status"] in ("not_run", "timeout") or (nop["status"] == "error" and nop.get("exit_code") not in (1, 2)):
        gates["nop"] = {"status": "error", "reason": nop.get("reason") or f"sandbox run {nop['status']}"}
    elif nop.get("exit_code") in (1, 2) and not passed_at_base:
        gates["nop"] = {"status": "passed", "reward": 0.0, "detail": f"exit code {nop['exit_code']}: "
                        + ("collection failed (the feature does not exist yet)" if nop.get("exit_code") == 2 or not fo
                           else f"{sum(v != 'passed' for v in fo.values())} feature test(s) failed")}
    else:
        gates["nop"] = {"status": "failed", "reward": 1.0 if fo and len(passed_at_base) == len(fo) else
                        round(len(passed_at_base) / max(1, len(fo)), 2),
                        "passed_without_reference": passed_at_base[:50],
                        "detail": "some feature tests already pass on the starting commit, so they do not test the task"}
    step("nop", gates["nop"])

    # 9. Oracle + regression: full suite with the reference and the feature tests
    oracle = sandbox.run_tests(base_tree, scratch, None, log, extra_files={**ref_overlay, feature_path: feature})
    runs["oracle"] = run_summary(oracle)
    oo = _outcomes(oracle)
    fo2 = feature_ids(oo)
    f2p = sorted(k for k, v in fo2.items() if v == "passed" and k not in passed_at_base)
    failing_feature = sorted(k for k, v in fo2.items() if v != "passed")
    if oracle["status"] in ("not_run", "timeout", "error") and not oo:
        gates["oracle"] = {"status": "error", "reason": oracle.get("reason") or f"sandbox run {oracle['status']}"}
        gates["regression"] = {"status": "error", "reason": gates["oracle"]["reason"]}
    else:
        ok = len(fo2) >= MIN_FEATURE_TESTS and not failing_feature and len(fo2) >= len(names)
        gates["oracle"] = {"status": "passed" if ok else "failed", "reward": 1.0 if ok else
                           round((len(fo2) - len(failing_feature)) / max(1, len(fo2)), 2),
                           "feature_tests": len(fo2), "failing": [{"test": k, "outcome": fo2[k]} for k in failing_feature][:30],
                           "expected_at_least": max(MIN_FEATURE_TESTS, len(names))}
        if len(fo2) < len(names):
            gates["oracle"]["detail"] = f"pytest ran {len(fo2)} of the {len(names)} test functions in the file"
        before = set(baseline_run.get("passed") or [])
        broken = sorted(t for t in before if oo.get(t) != "passed")
        p2p = sorted(t for t in before if oo.get(t) == "passed")
        gates["regression"] = {"status": "passed" if not broken else "failed", "pass_to_pass": len(p2p),
                               "broken": broken[:50], "broken_count": len(broken)}
    step("oracle", gates["oracle"])
    step("regression", gates["regression"])
    f2p_final = f2p
    p2p_final = sorted(t for t in (baseline_run.get("passed") or []) if oo.get(t) == "passed")

    # determinism: the feature tests pass again with the reference
    if gates["oracle"]["status"] == "passed":
        again = sandbox.run_tests(base_tree, scratch, [feature_path], log, extra_files={**ref_overlay, feature_path: feature})
        runs["deterministic"] = run_summary(again)
        fo3 = feature_ids(_outcomes(again))
        same = fo3 and all(fo3.get(k) == "passed" for k in f2p_final)
        gates["deterministic"] = {"status": "passed" if same else "failed",
                                  "detail": "second run: " + ", ".join(f"{v} {k}" for k, v in (again.get("counts") or {}).items())}
    else:
        gates["deterministic"] = {"status": "not_run", "reason": "the Oracle check did not pass"}
    step("deterministic", gates["deterministic"])

    # 10. wrong solutions
    if gates["oracle"]["status"] == "passed":
        plist = probes(base_tree, reference)
        results = []
        for p in plist:
            r = sandbox.run_tests(base_tree, scratch, [feature_path], log, extra_files={**p["overlay"], feature_path: feature})
            o = feature_ids(_outcomes(r))
            killed = bool(o) and any(o.get(k) != "passed" for k in f2p_final) or r.get("exit_code") == 2
            if r["status"] in ("not_run", "timeout") or (r["status"] == "error" and r.get("exit_code") not in (1, 2)):
                results.append({"id": p["id"], "description": p["description"], "result": "error",
                                "reason": r.get("reason") or r["status"]})
                continue
            results.append({"id": p["id"], "description": p["description"], "result": "rejected" if killed else "accepted",
                            "failing_tests": sorted(k for k in f2p_final if o.get(k) != "passed")[:10]})
        killed = sum(r["result"] == "rejected" for r in results)
        survived = [r for r in results if r["result"] == "accepted"]
        errors = [r for r in results if r["result"] == "error"]
        if errors:
            status = "error"
        elif not results:
            status = "not_applicable"
        else:  # rule: at least one partial solution rejected, and no more accepted than rejected
            status = "passed" if killed >= 1 and len(survived) <= killed else "failed"
        gates["wrong_solutions"] = {"status": status, "nop_rejected": gates["nop"]["status"] == "passed",
                                    "probes": results, "rejected": killed, "accepted": len(survived),
                                    "rule": "the no-op solution must fail (NOP), at least one partial solution must be "
                                            "rejected, and no more partial solutions accepted than rejected",
                                    **({"reason": "the reference is a single change region; only the NOP check applies"}
                                       if status == "not_applicable" else {})}
    else:
        gates["wrong_solutions"] = {"status": "not_run", "reason": "the Oracle check did not pass"}
    step("wrong_solutions", gates["wrong_solutions"])

    # near-duplicate check
    spec = spec_check["spec"]
    doc = " ".join([spec["title"], spec["problem_statement"], " ".join(spec["requirements"])])
    files = set(reference)
    best = {"similarity": 0.0}
    if others:
        from taskforge.similarity import jaccard, tfidf_cosine_matrix

        m = tfidf_cosine_matrix([doc] + [o[2] for o in others])
        for (oid, slug, _text_, ofiles), sim in zip(others, m[0][1:], strict=True):
            fj = jaccard(files, set(ofiles)) if ofiles else 0.0
            if sim > best["similarity"]:
                best = {"similarity": round(sim, 3), "task_id": oid, "slug": slug, "file_overlap": round(fj, 3)}
            if sim >= DUPLICATE_TEXT or (sim >= DUPLICATE_TEXT_WITH_FILES and fj >= DUPLICATE_FILES):
                gates["duplicate"] = {"status": "failed", "duplicate_of": {"task_id": oid, "slug": slug},
                                      "similarity": round(sim, 3), "file_overlap": round(fj, 3)}
                break
    if gates["duplicate"]["status"] == "not_run":
        gates["duplicate"] = {"status": "passed", "closest": best, "compared_with": len(others),
                              "thresholds": {"text": DUPLICATE_TEXT, "text_with_files": DUPLICATE_TEXT_WITH_FILES,
                                             "files": DUPLICATE_FILES}}
    step("duplicate", gates["duplicate"])
    report = finish()
    report["fail_to_pass"], report["pass_to_pass"] = f2p_final, p2p_final
    return report


# ------------------------------------------------------------------ the generate job


def _report_text(report: dict) -> str:
    lines = []
    for g in GATES:
        st = report["gates"][g]
        if st["status"] in ("passed", "not_applicable", "not_run"):
            continue
        lines.append(f"- {GATE_LABELS[g]}: {st['status'].upper()}")
        for k in ("problems", "passed_without_reference", "failing", "broken", "probes", "reason", "detail", "duplicate_of"):
            if st.get(k):
                lines.append(f"  {k}: {json.dumps(st[k], default=str)[:1500]}")
    nop = report["runs"].get("nop", {}).get("output_tail", "")
    orc = report["runs"].get("oracle", {}).get("output_tail", "")
    if orc:
        lines.append("Oracle run output (end):\n" + orc[-3000:])
    elif nop:
        lines.append("NOP run output (end):\n" + nop[-2000:])
    return "\n".join(lines)


GENERATE_RULES = """Rules for the task you create:
1. Implement the change as the REFERENCE SOLUTION in the repository's source files (write_file / replace_in_file).
   Follow the project's style. Do not add dependencies. Do not modify existing tests, conftest.py, or packaging
   and tool configuration files. Do not delete or rename files.
2. Create exactly ONE new pytest file with the FEATURE TESTS, named test_<feature>.py, in the directory where the
   project keeps its tests (for example tests/test_<feature>.py). At least {min_tests} test functions.
   The tests must: fail on the original code and pass with your change; test public behaviour through the
   interface you describe; be deterministic (no network, no sleeps, no randomness, no wall-clock time, no
   dependence on test order); import only the project, the standard library and pytest.
3. Tests run with `python -m pytest` from the repository root, Python 3.12, PYTHONPATH = the repository root and
   src/ (if any), network disabled, the project's declared dependencies installed from wheels.
4. You may run the tests with run_tests (at most 3 runs). The server runs its own validation afterwards; your
   description of test results is not used.
5. Call submit_task with a specification a developer can implement without seeing your code or your tests:
   problem statement, requirements, acceptance criteria (each mapped to the test functions that check it),
   constraints, expected behaviour and the public interface the tests use."""


def _slug_for(db, repository_id: int, title: str) -> str:
    base = slugify(title)
    slug, n = base, 2
    while db.scalar(select(CodingTask.id).where(CodingTask.repository_id == repository_id, CodingTask.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    return slug


def _baseline_of(ctx: Ctx) -> dict:
    with session_scope() as db:
        b = (ctx.session(db).tests or {}).get("baseline") or {}
    if not b.get("usable"):
        raise AgentError("run the test-environment step first: the existing suite must run in the sandbox")
    return b


def generate_one(ctx: Ctx, candidate: dict, baseline_run: dict, base_tree: Path, scratch: Path) -> dict:
    """Generate and validate one task. Returns {task_id, valid, status}."""
    with session_scope() as db:
        slug = _slug_for(db, ctx.repository_id, candidate["title"])
        task = CodingTask(workspace_id=ctx.workspace_id, repository_id=ctx.repository_id, slug=slug,
                          title=candidate["title"][:200], category=candidate.get("category", "feature")[:32],
                          status="generating", source="generated", starting_commit=ctx.base,
                          spec={"candidate": candidate, "session_id": ctx.session_id, "model": ctx.conf.model,
                                "repository": ctx.full_name, "attempts": []})
        db.add(task)
        db.flush()
        task_id = task.id
    tdir = factory_root(ctx.session_id) / "tasks" / slug
    log = ctx.log

    def step(gate: str, result: dict):
        ctx.run.step("test", "system", f"[{slug}] {GATE_LABELS[gate]}: {result['status']}",
                     {"task_id": task_id, "gate": gate, "status": result["status"]})

    ctx.run.step("stage", "system", f"generating task '{candidate['title']}' ({slug})", {"task_id": task_id})
    try:
        work = isolated_clone(ctx.git_dir, ctx.base, tdir / "work", f"devfactory/task-{slug}")
        with session_scope() as db:
            base_view = ctx.base_view(db)
            box = Toolbox(WorkView(work), base_view, ctx.summary, scratch=scratch, log=log)
            analysis = str((ctx.session(db).analysis or {}).get("summary", ""))[:2500]
            others = _existing_texts(db, ctx.repository_id, exclude_id=task_id)
        prompt = (f"Repository {ctx.full_name} at commit {ctx.base[:12]} (isolated work tree).\n\n"
                  f"Project summary: {analysis}\n\nTask to create (selected by a person):\n"
                  f"{json.dumps(candidate, indent=1)[:4000]}\n\n"
                  f"The existing suite has {len(baseline_run.get('passed') or [])} passing tests.\n\n"
                  + GENERATE_RULES.format(min_tests=MIN_FEATURE_TESTS)
                  + "\nInspect the relevant code first, then implement, write the tests and call submit_task.")
        attempts, report, spec_check, split = [], None, None, None
        tools = list(agent_tools.READ_TOOLS) + list(agent_tools.WRITE_TOOLS)
        for attempt in range(1 + max_repairs()):
            holder: dict = {}

            def finish(args, holder=holder):
                sp = split_change(work, ctx.base, args.get("feature_test_file", ""))
                sc = static_checks(sp, args)
                if not sc["passed"]:  # structural problems go straight back to the model
                    raise ToolError("not accepted yet: " + "; ".join(sc["problems"][:10]))
                holder.update(split=sp, check=sc)
                return sc["spec"]

            box.test_runs = []
            ctx.run.loop(box, prompt, tools, {"submit_task": finish},
                         max_turns=FACTORY_TURNS["generate" if attempt == 0 else "repair"])
            split, spec_check = holder["split"], holder["check"]
            ctx.run.step("stage", "system", f"[{slug}] submitted by the model; server validation starts (attempt "
                         f"{attempt + 1})", {"task_id": task_id, "attempt": attempt + 1})
            report = validate(base_tree, scratch, baseline_run, split["reference"], split["feature_path"],
                              split["feature"], spec_check, others, log, step)
            attempts.append({"attempt": attempt + 1, "valid": report["valid"],
                             "gates": {g: report["gates"][g]["status"] for g in GATES}, "at": report["validated_at"]})
            if report["valid"] or attempt >= max_repairs():
                break
            # The rejected attempt is evidence too: record it before the model gets the repair round.
            record_validation(ctx.workspace_id, ctx.repository_id, task_id, slug, tdir, report,
                              {"title": candidate.get("title", slug), "repository": ctx.full_name,
                               "starting_commit": ctx.base}, base_tree, baseline_run, kind=f"attempt {attempt + 1} (rejected)")
            ctx.run.check_cancel()
            prompt = (f"Repository {ctx.full_name} at commit {ctx.base[:12]} (isolated work tree, which still holds "
                      "your previous attempt).\n\nTask being created:\n"
                      f"{json.dumps(candidate, indent=1)[:4000]}\n\n"
                      "The server validated your task and it did NOT pass. Fix the reference implementation and/or the "
                      "feature tests in the work tree (the checks themselves do not change), then call submit_task "
                      f"again.\n\nServer report:\n{_report_text(report)}\n\n" + GENERATE_RULES.format(min_tests=MIN_FEATURE_TESTS))
    except (AgentError, JobCancelled, gitsafe.GitError, OSError) as exc:
        with session_scope() as db:
            t = db.get(CodingTask, task_id)
            t.status = "cancelled" if isinstance(exc, JobCancelled) else "failed"
            t.spec = {**(t.spec or {}), "error": str(exc)[:2000]}
        if isinstance(exc, JobCancelled):
            raise
        ctx.run.step("error", "system", f"[{slug}] generation failed: {exc}", {"task_id": task_id})
        return {"task_id": task_id, "slug": slug, "status": "failed", "error": str(exc)[:300]}

    from app.saas import factory_package

    spec = spec_check["spec"]
    reference_files = [{"path": p, "status": f["status"], "bytes": len(f["data"])} for p, f in split["reference"].items()]
    source_dir = tdir / "source"
    shutil.rmtree(source_dir, ignore_errors=True)
    for p, f in split["reference"].items():
        dest = source_dir / "reference" / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(f["data"])
    (source_dir / "tests").mkdir(parents=True, exist_ok=True)
    (source_dir / "tests" / "feature_test.py").write_bytes(split["feature"])
    patch = factory_package.unified_patch(base_tree, split["reference"])
    (source_dir / "reference.patch").write_text(patch)
    full_spec = {**spec, "repository": ctx.full_name, "starting_commit": ctx.base, "candidate": candidate,
                 "session_id": ctx.session_id, "model": ctx.conf.model, "reference_files": reference_files,
                 "feature_test_file": split["feature_path"], "test_names": spec_check["test_names"],
                 "fail_to_pass": report["fail_to_pass"] if report else [], "pass_to_pass_count": len(report["pass_to_pass"]) if report else 0,
                 "attempts": attempts, "generated_at": _now(), "requirements_installed": baseline_run.get("requirements", [])}
    status = "valid" if report and report["valid"] else "invalid"
    with session_scope() as db:
        t = db.get(CodingTask, task_id)
        t.title, t.category, t.status, t.spec = spec["title"][:200] or t.title, spec["category"], status, full_spec
        passed = sum(report["gates"][g]["status"] in ("passed", "not_applicable") for g in GATES)
        t.quality_score, t.quality_accepted = round(passed / len(GATES), 3), report["valid"]
    validation_run_id = record_validation(ctx.workspace_id, ctx.repository_id, task_id, slug, tdir, report, full_spec, base_tree,
                                           baseline_run, kind="generated")
    # Auto-register validated tasks to Task Library
    if status == "valid":
        with session_scope() as db:
            registered_id = _register_generated_task(db, ctx.session_id, slug, validation_run_id, full_spec)
            if registered_id:
                ctx.run.step("library", "system", f"[{slug}] auto-registered to Task Library",
                           {"task_id": task_id, "library_id": registered_id})
    shutil.rmtree(work, ignore_errors=True)  # the reference and the tests are kept under source/
    ctx.run.step("stage", "system", f"[{slug}] task is {status.upper()} ({passed}/{len(GATES)} gates)",
                 {"task_id": task_id, "status": status})
    return {"task_id": task_id, "slug": slug, "status": status}


def record_validation(workspace_id: int, repository_id: int, task_id: int, slug: str, tdir: Path, report: dict,
                      spec: dict, base_tree: Path, baseline_run: dict, *, kind: str) -> int:
    """Write the evidence files and the package (if valid) and store a ValidationRun + ValidationResult."""
    from app.saas import factory_package

    run_key = f"df-{task_id}-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}-{os.urandom(3).hex()}"
    evidence_dir = tdir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence = {"run_key": run_key, "kind": kind, "task": slug, "repository": spec.get("repository"),
                "starting_commit": spec.get("starting_commit"), "engine": "devfactory-sandbox",
                "sandbox": {"image": sandbox.image(), "network": "none", "limits": sandbox._limits()},
                "baseline": {k: baseline_run.get(k) for k in ("status", "counts", "test_count", "ran_at", "command")},
                **{k: report[k] for k in ("valid", "gates", "runs", "duration_s", "validated_at", "reason")},
                "fail_to_pass": report.get("fail_to_pass", []), "pass_to_pass_count": len(report.get("pass_to_pass", []))}
    ev_path = evidence_dir / f"{run_key}.json"
    ev_path.write_text(json.dumps(evidence, indent=1, default=str))
    (evidence_dir / "latest.json").write_text(json.dumps(evidence, indent=1, default=str))
    package_rel = ""
    if report["valid"]:
        pkg = factory_package.build(tdir, spec, report, base_tree, baseline_run)
        package_rel = str(pkg.relative_to(cfg.CONFIG.data_dir))
    rel = str(ev_path.relative_to(cfg.CONFIG.data_dir))
    g = report["gates"]
    with session_scope() as db:
        run = ValidationRun(workspace_id=workspace_id, repository_id=repository_id, run_key=run_key,
                            engine="devfactory-sandbox", engine_version="1", generated_at=report["validated_at"],
                            evidence_path=rel, all_valid=report["valid"])
        db.add(run)
        db.flush()
        db.add(ValidationResult(
            run_id=run.id, task_id=task_id, lint_passed=g["static"]["status"] == "passed",
            nop_reward=g["nop"].get("reward"), oracle_reward=g["oracle"].get("reward"), valid=report["valid"],
            regression_no_new_failures=(g["regression"]["status"] == "passed") if g["regression"]["status"] in ("passed", "failed") else None,
            details={"gates": {k: {kk: vv for kk, vv in v.items() if kk not in ("problems",)} | (
                {"problems": v["problems"][:20]} if v.get("problems") else {}) for k, v in g.items()},
                "kind": kind, "duration_s": report["duration_s"],
                "runs": {k: {kk: r.get(kk) for kk in ("status", "exit_code", "counts", "duration_s", "command")}
                         for k, r in report["runs"].items()},
                "fail_to_pass": report.get("fail_to_pass", [])[:200],
                "pass_to_pass_count": len(report.get("pass_to_pass", []))}))
        t = db.get(CodingTask, task_id)
        if t is not None:
            t.package_path = package_rel
        return run.id


@handler("factory.generate")
def generate(job: Job, log) -> dict:
    ctx = Ctx(job, log)
    ctx.require_stage("discovered")
    ids = [str(i) for i in (job.params or {}).get("candidate_ids") or []][:5]
    with session_scope() as db:
        cands = {c["id"]: c for c in ctx.session(db).suggestions or [] if isinstance(c, dict) and c.get("id")}
    chosen = [cands[i] for i in ids if i in cands]
    if not chosen:
        raise AgentError("select at least one candidate")
    ok, why = sandbox.available()
    if not ok:
        raise AgentError(f"the test sandbox is not available: {why}")
    baseline_run = _baseline_of(ctx)
    root = factory_root(ctx.session_id)
    base_tree = export_tree(ctx.git_dir, ctx.base, root / "base")
    results = []
    for c in chosen:
        ctx.run.check_cancel()
        results.append(generate_one(ctx, c, baseline_run, base_tree, root / "scratch"))
    valid = sum(r["status"] == "valid" for r in results)
    return {"session_id": ctx.session_id, "generated": len(results), "valid": valid, "tasks": results}


# ------------------------------------------------------------------ re-validation (repeatability)


def load_task_reference_from_dir(tdir: Path, spec: dict) -> dict[str, dict]:
    reference = {}
    for f in spec.get("reference_files") or []:
        p = tdir / "source" / "reference" / f["path"]
        if not p.is_file():
            raise AgentError(f"stored reference file {f['path']} is missing")
        reference[f["path"]] = {"data": p.read_bytes(), "status": f.get("status", "M")}
    return reference


def load_task_sources(task: CodingTask) -> tuple[dict, str, bytes, Path]:
    spec = task.spec or {}
    sid = int(spec.get("session_id") or 0)
    tdir = factory_root(sid) / "tasks" / task.slug
    src = tdir / "source"
    if not (src / "tests" / "feature_test.py").is_file():
        raise AgentError("the stored task sources are missing; the task cannot be re-validated")
    reference = load_task_reference_from_dir(tdir, spec)
    return reference, spec.get("feature_test_file", ""), (src / "tests" / "feature_test.py").read_bytes(), tdir


@handler("factory.validate")
def revalidate(job: Job, log) -> dict:
    """Run every gate again from the stored reference and tests, on a fresh export of the starting commit."""
    task_id = int((job.params or {}).get("task_id") or 0)
    with session_scope() as db:
        t = db.get(CodingTask, task_id)
        if t is None or t.workspace_id != job.workspace_id or t.source != "generated":
            raise AgentError("generated task not found")
        repo = db.get(ConnectedRepository, t.repository_id)
        git_dir = agent.git_dir_of(repo)
        reference, feature_path, feature, tdir = load_task_sources(t)
        spec, slug, base = dict(t.spec or {}), t.slug, t.starting_commit
        others = _existing_texts(db, t.repository_id, exclude_id=t.id)
        sid = int(spec.get("session_id") or 0)
        s = db.get(AgentSession, sid)
        baseline_run = (s.tests or {}).get("baseline") if s else None
        ws, repo_id = t.workspace_id, t.repository_id
    ok, why = sandbox.available()
    if not ok:
        raise AgentError(f"the test sandbox is not available: {why}")
    root = factory_root(sid)
    base_tree = export_tree(git_dir, base, root / "base")
    if not baseline_run or not baseline_run.get("usable") or (job.params or {}).get("fresh_baseline"):
        r = sandbox.run_tests(base_tree, root / "scratch", None, log)
        oc = _outcomes(r)
        baseline_run = {**run_summary(r), "test_count": len(oc), "passed": sorted(k for k, v in oc.items() if v == "passed"),
                        "usable": r["status"] in ("passed", "failed") and any(v == "passed" for v in oc.values()),
                        "ran_at": _now(), "requirements": sandbox.detect(base_tree).get("requirements", [])}
    feature_src = feature.decode("utf-8", "replace")
    norm, problems = check_spec(spec, feature_src)
    split_problems = []
    for p in reference:
        if is_test_path(p) or p.rsplit("/", 1)[-1] in DEP_FILES:
            split_problems.append(f"{p}: not allowed in a reference implementation")
    sc = {"passed": not (problems or split_problems), "problems": split_problems + problems, "spec": norm,
          "test_names": test_names(feature_src),
          "warnings": [f"test {x} is not mapped to an acceptance criterion" for x in norm["unmapped_tests"]]}
    report = validate(base_tree, root / "scratch", baseline_run, reference, feature_path, feature, sc, others, log)
    spec["fail_to_pass"] = report["fail_to_pass"]
    spec["pass_to_pass_count"] = len(report["pass_to_pass"])
    spec["last_validated_at"] = report["validated_at"]
    passed = sum(report["gates"][g]["status"] in ("passed", "not_applicable") for g in GATES)
    with session_scope() as db:
        t = db.get(CodingTask, task_id)
        t.status, t.spec = ("valid" if report["valid"] else "invalid"), spec
        t.quality_score, t.quality_accepted = round(passed / len(GATES), 3), report["valid"]
    run_id = record_validation(ws, repo_id, task_id, slug, tdir, report, spec, base_tree, baseline_run, kind="revalidation")
    return {"task_id": task_id, "valid": report["valid"], "validation_run_id": run_id,
            "gates": {g: report["gates"][g]["status"] for g in GATES}}
