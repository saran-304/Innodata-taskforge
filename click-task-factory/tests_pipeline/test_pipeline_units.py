"""Unit tests for TaskForge pipeline components (no Docker, no network)."""

from __future__ import annotations

import importlib.util
import json
import textwrap
import tomllib
from pathlib import Path

import pytest

from taskforge import diversity, patchapply, similarity
from taskforge.builder import render_task_toml
from taskforge.config import BASELINE_COMMIT, Settings
from taskforge.discovery import norm_title, validate
from taskforge.harbor import parse_job_dir
from taskforge.reference import added_symbols, changed_files

FACTORY = Path(__file__).resolve().parents[1]
SETTINGS = Settings()
HAS_BASELINE = (SETTINGS.baseline_repo / ".git").exists()


# ----------------------------------------------------------- patch applier

PATCH = textwrap.dedent(
    """\
    diff --git a/pkg/a.py b/pkg/a.py
    index 1111111..2222222 100644
    --- a/pkg/a.py
    +++ b/pkg/a.py
    @@ -1,3 +1,4 @@
     one
    +inserted
     two
     three
    diff --git a/pkg/new.py b/pkg/new.py
    new file mode 100644
    index 0000000..3333333
    --- /dev/null
    +++ b/pkg/new.py
    @@ -0,0 +1,2 @@
    +hello
    +world
    """
)


def test_patch_applies_modification_and_new_file(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("one\ntwo\nthree\n")
    changed = patchapply.apply(PATCH, tmp_path)
    assert changed == ["pkg/a.py", "pkg/new.py"]
    assert (tmp_path / "pkg" / "a.py").read_text() == "one\ninserted\ntwo\nthree\n"
    assert (tmp_path / "pkg" / "new.py").read_text() == "hello\nworld\n"


def test_patch_finds_hunk_at_offset(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("zero\nextra\none\ntwo\nthree\n")
    patchapply.apply(PATCH, tmp_path)
    assert (tmp_path / "pkg" / "a.py").read_text() == "zero\nextra\none\ninserted\ntwo\nthree\n"


def test_patch_mismatch_writes_nothing(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("different\ncontent\n")
    with pytest.raises(patchapply.PatchError):
        patchapply.apply(PATCH, tmp_path)
    assert not (tmp_path / "pkg" / "new.py").exists()
    assert (tmp_path / "pkg" / "a.py").read_text() == "different\ncontent\n"


def test_patch_check_mode_does_not_write(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("one\ntwo\nthree\n")
    patchapply.apply(PATCH, tmp_path, check=True)
    assert (tmp_path / "pkg" / "a.py").read_text() == "one\ntwo\nthree\n"
    assert not (tmp_path / "pkg" / "new.py").exists()


def test_patch_rejects_path_traversal(tmp_path):
    bad = PATCH.replace("pkg/new.py", "../escape.py")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("one\ntwo\nthree\n")
    with pytest.raises(patchapply.PatchError):
        patchapply.apply(bad, tmp_path)


def test_reference_patch_helpers():
    assert changed_files(PATCH) == ["pkg/a.py", "pkg/new.py"]
    assert added_symbols("+def foo():\n+    pass\n+class Bar:\n") == ["Bar", "foo"]


# ----------------------------------------------------------------- grader


def _load_grade():
    spec = importlib.util.spec_from_file_location("grade", FACTORY / "taskforge" / "templates" / "grade.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


JUNIT = """<?xml version="1.0"?><testsuites><testsuite>
<testcase classname="tests.test_basic" name="test_ok[1]"/>
<testcase classname="tests.test_basic" name="test_bad"><failure message="x"/></testcase>
<testcase classname="tests.test_utils.test_echo" name="test_skip"><skipped/></testcase>
<testcase classname="tests.test_basic.TestThing" name="test_m"/>
</testsuite></testsuites>"""


def test_grader_parses_junit_ids(tmp_path):
    grade = _load_grade()
    (tmp_path / "r.xml").write_text(JUNIT)
    statuses = grade.load_statuses(tmp_path / "r.xml")
    assert statuses == {
        "tests/test_basic.py::test_ok[1]": "passed",
        "tests/test_basic.py::test_bad": "failed",
        "tests/test_utils/test_echo.py::test_skip": "skipped",
        "tests/test_basic.py::TestThing::test_m": "passed",
    }


@pytest.mark.parametrize(
    ("p2p", "expected"),
    [(["tests/test_basic.py::test_ok[1]"], 1), (["tests/test_basic.py::test_bad"], 0), (["tests/missing.py::t"], 0)],
)
def test_grader_reward(tmp_path, monkeypatch, p2p, expected):
    grade = _load_grade()
    (tmp_path / "reg.xml").write_text(JUNIT)
    (tmp_path / "feat.xml").write_text(
        '<testsuites><testsuite><testcase classname="test_outputs" name="test_f"/></testsuite></testsuites>'
    )
    (tmp_path / "f2p.json").write_text(json.dumps({"tests": ["test_outputs.py::test_f"]}))
    (tmp_path / "p2p.json").write_text(json.dumps({"tests": p2p}))
    monkeypatch.setattr(
        "sys.argv",
        ["grade", "--fail-to-pass", str(tmp_path / "f2p.json"), "--pass-to-pass", str(tmp_path / "p2p.json"),
         "--feature-report", str(tmp_path / "feat.xml"), "--regression-report", str(tmp_path / "reg.xml"),
         "--out-dir", str(tmp_path)],
    )
    grade.main()
    assert (tmp_path / "reward.txt").read_text().strip() == str(expected)


def test_grader_missing_report_gives_zero(tmp_path, monkeypatch):
    grade = _load_grade()
    (tmp_path / "f2p.json").write_text('{"tests": []}')
    (tmp_path / "p2p.json").write_text('{"tests": []}')
    monkeypatch.setattr(
        "sys.argv",
        ["grade", "--fail-to-pass", str(tmp_path / "f2p.json"), "--pass-to-pass", str(tmp_path / "p2p.json"),
         "--feature-report", str(tmp_path / "nope.xml"), "--regression-report", str(tmp_path / "nope2.xml"),
         "--out-dir", str(tmp_path)],
    )
    grade.main()
    assert (tmp_path / "reward.txt").read_text().strip() == "0"


# ------------------------------------------------- similarity / diversity


def test_tokens_drop_stopwords_and_split_identifiers():
    assert similarity.tokens("Add the retry_backoff option") == ["retry", "backoff"]


def test_tfidf_identical_documents_score_one():
    m = similarity.tfidf_cosine_matrix(["retry failing callback", "retry failing callback", "roff manual page"])
    assert m[0][1] == pytest.approx(1.0)
    assert m[0][2] == pytest.approx(0.0)


def test_selection_skips_similar_tasks():
    pairs = [
        {"a": "x", "b": "y", "too_similar": True},
        {"a": "x", "b": "z", "too_similar": False},
        {"a": "y", "b": "z", "too_similar": False},
    ]
    chosen, skipped = diversity.select(["x", "y", "z"], pairs, limit=5)
    assert chosen == ["x", "z"]
    assert "too similar" in skipped["y"]


def test_selection_respects_limit():
    chosen, skipped = diversity.select(list("abcdef"), [], limit=5)
    assert chosen == list("abcde") and skipped == {"f": "limit reached"}


# ---------------------------------------------------------- discovery


def _cand(**kw):
    base = {
        "title": "Shiny new thing",
        "problem": "p",
        "existing_behavior": "e",
        "proposed_behavior": "Adds a new shiny capability",
        "implementation_approach": "i",
        "relevant_modules": ["src/click/core.py"],
        "acceptance_criteria": ["a"],
        "test_scenarios": ["t"],
        "dependencies": [],
        "novelty": "n",
        "source": "unit",
    }
    base.update(kw)
    return base


ANALYSIS = {"source": {"modules": [{"module": "click.core"}, {"module": "click.termui"}]}}


@pytest.mark.skipif(not HAS_BASELINE, reason="baseline clone not present")
def test_discovery_rejects_existing_feature_by_probe():
    cand = _cand(novelty_probes=[{"type": "symbol_absent", "path": "src/click/termui.py", "symbol": "prompt"}])
    [res] = validate([cand], ANALYSIS, SETTINGS, {})
    assert res["status"] == "rejected"
    assert any("already exists upstream" in r for r in res["rejection_reasons"])


@pytest.mark.skipif(not HAS_BASELINE, reason="baseline clone not present")
def test_discovery_accepts_absent_feature_with_evidence():
    cand = _cand(novelty_probes=[{"type": "symbol_absent", "path": "src/click/termui.py", "symbol": "definitely_new"}])
    [res] = validate([cand], ANALYSIS, SETTINGS, {})
    assert res["status"] == "accepted" and res["novelty_verified"]


def test_discovery_rejects_bugfix_and_unrelated_and_schema():
    results = validate(
        [
            _cand(title="Fix crash in parser", novelty_probes=[]),
            _cand(title="Totally different", relevant_modules=["django/models.py"]),
            _cand(title="Incomplete", problem=""),
        ],
        ANALYSIS,
        SETTINGS,
        {},
    )
    reasons = {r["title"]: " ".join(r["rejection_reasons"]) for r in results}
    assert "bug-fix" in reasons["Fix crash in parser"]
    assert "unrelated" in reasons["Totally different"]
    assert "schema" in reasons["Incomplete"]


def test_discovery_without_probe_is_not_accepted():
    [res] = validate([_cand()], ANALYSIS, SETTINGS, {})
    assert res["status"] == "needs_probe"


def test_discovery_merges_lineage():
    packaged = _cand(title="Packaged", task_source="pkg-x", origin_candidates=["Raw idea ‑ v1"], novelty_probes=[])
    raw = _cand(title="Raw idea - v1")
    results = validate([raw, packaged], ANALYSIS, SETTINGS, {})
    merged = next(r for r in results if r["title"] == "Raw idea - v1")
    assert merged["status"] == "merged" and merged["merged_into"] == "pkg-x"
    assert norm_title("A‑B") == "a-b"


# ------------------------------------------------------------- builder


def test_task_toml_is_valid_and_pinned_to_baseline():
    spec = {"slug": "demo", "title": "Demo", "category": "x"}
    data = tomllib.loads(render_task_toml(spec, SETTINGS, {"fail_to_pass": 3, "pass_to_pass": 10}))
    assert data["metadata"]["base_commit"] == BASELINE_COMMIT
    assert BASELINE_COMMIT in data["task"]["description"]
    assert data["verifier"]["environment_mode"] == "separate"
    assert data["artifacts"] == ["/app/src"]
    assert data["metadata"]["fail_to_pass_count"] == 3


# ------------------------------------------------- harbor result parsing


LEGACY = FACTORY / "validation"


@pytest.mark.skipif(not LEGACY.exists(), reason="legacy evidence missing")
def test_parse_legacy_manpage_oracle_clean_patch():
    job = next((LEGACY / "manpage-oracle-clean-patch").iterdir())
    res = parse_job_dir(job, "oracle")
    assert res["reward"] == 1.0 and res["outcome"] == "completed"


@pytest.mark.skipif(not LEGACY.exists(), reason="legacy evidence missing")
def test_parse_legacy_errored_run_is_environment_error():
    job = next((LEGACY / "manpage-nop").iterdir())
    res = parse_job_dir(job, "nop")
    assert res["outcome"] == "environment_error" and res["reward"] is None


def test_parse_async_legacy_missing_click_is_environment_error():
    root = FACTORY / "evidence" / "async-nop"
    if not root.exists():
        pytest.skip("legacy evidence missing")
    res = parse_job_dir(next(root.iterdir()), "nop")
    assert res["outcome"] == "environment_error"
    assert res["environment_note"]
