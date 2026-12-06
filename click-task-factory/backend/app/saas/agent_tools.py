"""Tools the AI Engineer may call, and server-side validation of what it submits.

The model never gets a shell. It can only call the functions declared here; each one checks its
arguments itself. Repository content is untrusted data: it is returned to the model as data, and
nothing in it can widen what a tool may do.

* Read tools work on a pinned commit of the bare mirror (analysis, discovery, planning, chat) or
  on the session's isolated work tree (implementation). Likely secret files are never read.
* Write tools exist only in the implementation stage, only inside the work tree, and refuse
  ``.git/``, CI workflow files, likely secret files, oversized and binary content.
* ``run_tests`` runs the fixed pytest command in the Docker sandbox (``sandbox.py``).
* ``submit_*`` tools end a stage. Their payloads are validated here: evidence must point at files
  that exist at the pinned commit, so the model cannot cite code that is not there.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from sqlalchemy import select

from app.saas import gitsafe, indexer, sandbox
from app.saas.models import BlobAnalysis, RepositoryFile

MAX_READ_BYTES = 512 * 1024
MAX_READ_LINES = 400
MAX_WRITE_BYTES = 200_000
MAX_CHANGED_FILES = int(os.environ.get("DEVFACTORY_AGENT_MAX_FILES", "30"))
MAX_TEST_RUNS = int(os.environ.get("DEVFACTORY_AGENT_MAX_TEST_RUNS", "3"))
SECRET_RE = re.compile(
    r"(^|/)(\.env(\.(?!example$|sample$|template$)[^/]*)?|[^/]*\.(pem|key|p12|pfx|keystore|jks)|id_(rsa|dsa|ecdsa|ed25519)[^/]*"
    r"|\.npmrc|\.pypirc|\.netrc|\.git-credentials|credentials(\.json)?|secrets?\.(json|ya?ml|toml)|service[-_]account[^/]*\.json)$",
    re.I)
WRITE_DENY = (".git/", ".github/workflows/")
CATEGORIES = ("bug", "security", "tech_debt", "performance", "testing", "docs", "architecture")
SEVERITIES = ("low", "medium", "high", "critical")
KINDS = ("feature", "improvement", "fix", "security", "tests", "docs", "refactor")
COMPLEXITY = ("low", "medium", "high")


class ToolError(Exception):
    """A problem the model can correct; the message is returned to it as the tool result."""


def clean_path(p) -> str:
    p = str(p or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    parts = p.split("/")
    if (not p or p.startswith("/") or "\0" in p or len(p) > 500 or any(x in ("", ".", "..") for x in parts)
            or parts[0] == ".git"):
        raise ToolError(f"invalid path {p!r}: use a relative path inside the repository")
    return p


def is_secret(path: str) -> bool:
    return bool(SECRET_RE.search(path))


def _numbered(text: str, start: int, end: int | None) -> dict:
    lines = text.splitlines()
    total = len(lines)
    start = max(1, int(start or 1))
    end = min(total, int(end) if end else start + MAX_READ_LINES - 1, start + MAX_READ_LINES - 1)
    body = "\n".join(f"{n:>5}| {lines[n - 1][:400]}" for n in range(start, end + 1)) if total else ""
    return {"total_lines": total, "start_line": start, "end_line": end, "content": body,
            "more": end < total}


# ------------------------------------------------------------------ repository views


class CommitView:
    """Read-only view of the indexed commit in the bare mirror."""

    writable = False

    def __init__(self, db, git_dir: Path, sha: str, index_id: int):
        self.git_dir, self.sha, self.index_id = git_dir, sha, index_id
        rows = db.execute(select(RepositoryFile.path, RepositoryFile.size, RepositoryFile.language, RepositoryFile.kind,
                                 RepositoryFile.blob_sha).where(RepositoryFile.index_id == index_id)).all()
        self._files = {r.path: {"path": r.path, "size": r.size, "language": r.language, "kind": r.kind, "blob": r.blob_sha}
                       for r in rows}
        self._db = db

    def files(self) -> list[dict]:
        return list(self._files.values())

    def exists(self, path: str) -> bool:
        return path in self._files

    def read(self, path: str) -> str:
        if path not in self._files:
            raise ToolError(f"{path} does not exist at commit {self.sha[:12]}")
        try:
            data = gitsafe.read_file(self.git_dir, self.sha, path, MAX_READ_BYTES)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        if b"\0" in data[:8000]:
            raise ToolError(f"{path} is a binary file")
        return data.decode("utf-8", "replace")

    def search(self, query: str, regex: bool, prefix: str) -> list[dict]:
        try:
            return gitsafe.grep(self.git_dir, self.sha, query, regex=regex, path_prefix=prefix, max_results=60)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        except gitsafe.GitError:
            raise ToolError("the search pattern was rejected by git grep") from None

    def analysis(self, path: str) -> dict:
        f = self._files.get(path)
        if not f:
            return {}
        row = self._db.scalar(select(BlobAnalysis).where(BlobAnalysis.blob_sha == f["blob"],
                                                         BlobAnalysis.analyzer_version == indexer.ANALYZER_VERSION))
        return row.data if row else {}

    def analyses(self) -> list[tuple[str, dict]]:
        by_blob: dict[str, list[str]] = {}
        for f in self._files.values():
            by_blob.setdefault(f["blob"], []).append(f["path"])
        out = []
        blobs = list(by_blob)
        for i in range(0, len(blobs), 500):
            for row in self._db.scalars(select(BlobAnalysis).where(BlobAnalysis.blob_sha.in_(blobs[i:i + 500]),
                                                                   BlobAnalysis.analyzer_version == indexer.ANALYZER_VERSION)):
                out += [(p, row.data) for p in by_blob[row.blob_sha]]
        return out


class WorkView:
    """The session's isolated work tree (a separate clone on the agent branch)."""

    writable = True

    def __init__(self, work: Path):
        self.root = work.resolve()

    def _abs(self, path: str) -> Path:
        target = self.root / path
        cur = self.root
        for part in path.split("/"):  # no component may be a symlink (no escape from the work tree)
            cur = cur / part
            if cur.is_symlink():
                raise ToolError(f"{path} goes through a symbolic link")
        if self.root not in target.resolve().parents:
            raise ToolError(f"{path} is outside the repository")
        return target

    def files(self) -> list[dict]:
        out = []
        for root, dirs, files in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs if d != ".git")
            for name in sorted(files):
                p = Path(root) / name
                rel = p.relative_to(self.root).as_posix()
                if p.is_symlink():
                    continue
                lang = indexer.language_of(rel)
                out.append({"path": rel, "size": p.stat().st_size, "language": lang, "kind": indexer.kind_of(rel, lang)})
                if len(out) >= 20000:
                    return out
        return out

    def exists(self, path: str) -> bool:
        try:
            return self._abs(path).is_file()
        except ToolError:
            return False

    def read(self, path: str) -> str:
        p = self._abs(path)
        if not p.is_file():
            raise ToolError(f"{path} does not exist")
        if p.stat().st_size > MAX_READ_BYTES:
            raise ToolError(f"{path} is larger than {MAX_READ_BYTES // 1024} KB")
        data = p.read_bytes()
        if b"\0" in data[:8000]:
            raise ToolError(f"{path} is a binary file")
        return data.decode("utf-8", "replace")

    def search(self, query: str, regex: bool, prefix: str) -> list[dict]:
        if not query or len(query) > 200:
            raise ToolError("search text must be 1–200 characters")
        try:
            pat = re.compile(query if regex else re.escape(query), re.I)
        except re.error as exc:
            raise ToolError(f"invalid regular expression: {exc}") from None
        results = []
        for f in self.files():
            if prefix and not f["path"].startswith(prefix):
                continue
            if f["size"] > 1024 * 1024 or is_secret(f["path"]):
                continue
            try:
                text = self.read(f["path"])
            except ToolError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if pat.search(line[:2000]):
                    results.append({"path": f["path"], "line": n, "text": line[:300]})
                    if len(results) >= 60:
                        return results
        return results

    def write(self, path: str, content: str) -> dict:
        if any(path.startswith(d) for d in WRITE_DENY):
            raise ToolError(f"writing to {path} is not allowed (repository metadata and CI workflows are protected)")
        if is_secret(path):
            raise ToolError(f"{path} looks like a secrets file; the AI Engineer does not write those")
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError(f"content is larger than {MAX_WRITE_BYTES // 1000} KB")
        if "\0" in content:
            raise ToolError("binary content is not allowed")
        p = self._abs(path)
        created = not p.exists()
        if p.exists() and not p.is_file():
            raise ToolError(f"{path} is a directory")
        p.parent.mkdir(parents=True, exist_ok=True)
        if self.root not in p.parent.resolve().parents and p.parent.resolve() != self.root:
            raise ToolError(f"{path} is outside the repository")
        p.write_bytes(data)
        return {"path": path, "created": created, "bytes": len(data)}


# ------------------------------------------------------------------ tool declarations

def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
EVIDENCE = {"type": "array", "description": "files (and lines) in the repository that support this item",
            "items": _obj({"path": S, "line": I}, ["path"])}

READ_TOOLS = {
    "repo_overview": ("Facts from the repository index: languages, frameworks, dependencies, entry points, "
                      "most-imported modules, test layout and static-analysis risk counts.", _obj({})),
    "list_files": ("List files (path, size, language, kind). Filter by a path prefix.",
                   _obj({"path_prefix": S, "limit": I})),
    "read_file": (f"Read a text file with line numbers (at most {MAX_READ_LINES} lines per call).",
                  _obj({"path": S, "start_line": I, "end_line": I}, ["path"])),
    "search_code": ("Search file contents (case-insensitive). Fixed text unless regex is true.",
                    _obj({"query": S, "regex": B, "path_prefix": S}, ["query"])),
    "find_symbol": ("Find where a function or class is defined (Python and JavaScript, from the index).",
                    _obj({"name": S}, ["name"])),
    "list_findings": ("Static-analysis findings from the index (e.g. bare except, eval, shell=True, "
                      "high complexity, TODO markers). Optional minimum severity.", _obj({"min_severity": S})),
}
WRITE_TOOLS = {
    "write_file": ("Create or overwrite a text file in the isolated work tree.", _obj({"path": S, "content": S}, ["path", "content"])),
    "replace_in_file": ("Replace one exact occurrence of old_text with new_text in a file of the work tree. "
                        "old_text must appear exactly once.", _obj({"path": S, "old_text": S, "new_text": S},
                                                                    ["path", "old_text", "new_text"])),
    "run_tests": (f"Run the project's pytest suite (or up to 10 selectors such as tests/test_x.py::test_y) in the "
                  f"isolated sandbox without network. At most {MAX_TEST_RUNS} runs per job.",
                  _obj({"selectors": {"type": "array", "items": S}})),
}
FINDING = _obj({"title": S, "category": {"type": "string", "enum": list(CATEGORIES)},
                "severity": {"type": "string", "enum": list(SEVERITIES)}, "detail": S, "evidence": EVIDENCE},
               ["title", "category", "severity", "detail", "evidence"])
SUBMIT_TOOLS = {
    "submit_analysis": ("Finish the analysis. Every finding must cite evidence in the repository.", _obj({
        "summary": S, "architecture": S,
        "components": {"type": "array", "items": _obj({"name": S, "path": S, "purpose": S}, ["name", "path", "purpose"])},
        "findings": {"type": "array", "items": FINDING},
        "test_assessment": S}, ["summary", "architecture", "findings"])),
    "submit_suggestions": ("Finish feature discovery with 1–8 suggestions that fit this repository.", _obj({
        "suggestions": {"type": "array", "items": _obj({
            "title": S, "kind": {"type": "string", "enum": list(KINDS)}, "rationale": S,
            "complexity": {"type": "string", "enum": list(COMPLEXITY)}, "risks": S, "evidence": EVIDENCE},
            ["title", "kind", "rationale", "complexity", "risks", "evidence"])}}, ["suggestions"])),
    "submit_plan": ("Finish planning with a concrete development plan.", _obj({
        "title": S, "summary": S, "subtasks": {"type": "array", "items": S},
        "files": {"type": "array", "items": _obj({"path": S, "action": {"type": "string", "enum": ["modify", "create"]},
                                                  "reason": S}, ["path", "action", "reason"])},
        "acceptance_criteria": {"type": "array", "items": S},
        "tests": {"type": "array", "items": _obj({"path": S, "description": S}, ["description"])},
        "risks": {"type": "array", "items": S}},
        ["title", "summary", "subtasks", "files", "acceptance_criteria", "tests"])),
    "finish_implementation": ("Finish the implementation: summarise what you changed and how you tested it. "
                              "The server then runs the tests itself.", _obj({"summary": S, "notes": S}, ["summary"])),
    "submit_review": ("Finish the code review of the diff. This review is advisory; only a person approves.", _obj({
        "verdict": {"type": "string", "enum": ["looks_good", "needs_changes"]}, "summary": S,
        "issues": {"type": "array", "items": _obj({"path": S, "line": I, "severity": {"type": "string", "enum": list(SEVERITIES)},
                                                   "comment": S}, ["path", "severity", "comment"])}},
        ["verdict", "summary", "issues"])),
}


def declarations(names: list[str]):
    from google.genai import types

    table = {**READ_TOOLS, **WRITE_TOOLS, **SUBMIT_TOOLS}
    return [types.Tool(function_declarations=[
        types.FunctionDeclaration(name=n, description=table[n][0], parameters_json_schema=table[n][1]) for n in names])]


# ------------------------------------------------------------------ execution


class Toolbox:
    """Executes tool calls for one job. ``summary`` is the index summary of the pinned commit;
    ``base`` is the CommitView used for evidence checks (always the pinned commit)."""

    def __init__(self, view, base: CommitView, summary: dict, *, scratch: Path | None = None, log=None):
        self.view, self.base, self.summary = view, base, summary
        self.scratch, self.log = scratch, log or (lambda _m: None)
        self.changed: set[str] = set()
        self.test_runs: list[dict] = []

    # read tools
    def repo_overview(self) -> dict:
        s = self.summary or {}
        top = sorted({f["path"].split("/")[0] + ("/" if "/" in f["path"] else "") for f in self.view.files()})[:80]
        return {"top_level": top, "languages": s.get("languages", [])[:10], "frameworks": s.get("frameworks", []),
                "dependencies": [{"name": d.get("name"), "spec": d.get("spec", ""), "file": d.get("file")}
                                 for d in s.get("dependencies", [])][:60],
                "entry_points": s.get("entry_points", [])[:20],
                "important_modules": (s.get("architecture") or {}).get("important_modules", [])[:15],
                "complex_functions": s.get("complex_functions", [])[:10], "directories": s.get("directories", [])[:30],
                "tests": {k: v for k, v in (s.get("tests") or {}).items() if k != "python_modules_without_test_import"},
                "risks": (s.get("risks") or {}).get("counts", {}),
                "file_count": len(self.view.files())}

    def list_files(self, path_prefix: str = "", limit: int = 200) -> dict:
        prefix = str(path_prefix or "").lstrip("/")
        rows = [f for f in self.view.files() if f["path"].startswith(prefix)]
        limit = max(1, min(int(limit or 200), 500))
        return {"total": len(rows), "files": [{k: f[k] for k in ("path", "size", "language", "kind")} for f in rows[:limit]],
                "truncated": len(rows) > limit}

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> dict:
        path = clean_path(path)
        if is_secret(path):
            raise ToolError(f"{path} looks like a secrets file and is never sent to the model")
        return {"path": path, **_numbered(self.view.read(path), start_line, end_line)}

    def search_code(self, query: str, regex: bool = False, path_prefix: str = "") -> dict:
        prefix = clean_path(path_prefix) if path_prefix else ""
        hits = [h for h in self.view.search(str(query), bool(regex), prefix) if not is_secret(h["path"])]
        return {"matches": hits, "count": len(hits), "limited_to": 60}

    def find_symbol(self, name: str) -> dict:
        name = str(name or "").strip()
        if not name or len(name) > 200:
            raise ToolError("give a symbol name")
        hits = []
        for path, a in self.base.analyses():
            for kind in ("functions", "classes"):
                for item in a.get(kind, []):
                    n = item.get("name", "")
                    if n == name or n.endswith("." + name):
                        hits.append({"path": path, "kind": kind[:-1] if kind == "functions" else "class", "name": n,
                                     "line": item.get("line"), "end_line": item.get("end_line")})
        note = "locations are from the pinned base commit" if self.view.writable else ""
        return {"matches": hits[:50], "note": note}

    def list_findings(self, min_severity: str = "low") -> dict:
        rank = {s: i for i, s in enumerate(SEVERITIES)}
        floor = rank.get(str(min_severity or "low"), 0)
        out = []
        for path, a in self.base.analyses():
            for f in a.get("findings", []):
                if rank.get(f.get("severity"), 0) >= floor:
                    out.append({"path": path, **f})
            if floor == 0 and a.get("todo_lines"):
                out.append({"path": path, "rule": "todo", "severity": "low", "lines": a["todo_lines"][:10]})
        return {"findings": out[:150], "count": len(out)}

    # write tools
    def _note_change(self, path: str) -> None:
        if path not in self.changed and len(self.changed) >= MAX_CHANGED_FILES:
            raise ToolError(f"at most {MAX_CHANGED_FILES} files may be changed in one session")
        self.changed.add(path)

    def write_file(self, path: str, content: str) -> dict:
        if not self.view.writable:
            raise ToolError("files can only be written during implementation")
        path = clean_path(path)
        self._note_change(path)
        return self.view.write(path, str(content))

    def replace_in_file(self, path: str, old_text: str, new_text: str) -> dict:
        if not self.view.writable:
            raise ToolError("files can only be written during implementation")
        path = clean_path(path)
        text = self.view.read(path)
        n = text.count(str(old_text)) if old_text else 0
        if n != 1:
            raise ToolError(f"old_text occurs {n} times in {path}; it must occur exactly once (include more context)")
        self._note_change(path)
        return self.view.write(path, text.replace(str(old_text), str(new_text), 1))

    def run_tests(self, selectors: list[str] | None = None) -> dict:
        if not self.view.writable or self.scratch is None:
            raise ToolError("tests run only during implementation")
        if len(self.test_runs) >= MAX_TEST_RUNS:
            raise ToolError(f"the limit of {MAX_TEST_RUNS} test runs for this job is reached; finish the implementation")
        try:
            r = sandbox.run_tests(self.view.root, self.scratch, selectors, self.log)
        except ValueError as exc:
            raise ToolError(str(exc)) from None
        self.test_runs.append(r)
        return {k: r.get(k) for k in ("status", "exit_code", "counts", "command", "reason")} | {
            "output_tail": (r.get("output") or "")[-6000:]}

    def call(self, name: str, args: dict) -> dict:
        fn = getattr(self, name, None) if name in READ_TOOLS or name in WRITE_TOOLS else None
        if fn is None:
            raise ToolError(f"unknown tool {name!r}")
        try:
            return fn(**(args or {}))
        except TypeError as exc:
            raise ToolError(f"bad arguments for {name}: {exc}") from None


# ------------------------------------------------------------------ submission validation


def _text(v, limit: int) -> str:
    return str(v or "").strip()[:limit]


def check_evidence(base: CommitView, items) -> tuple[list[dict], list[str]]:
    good, bad = [], []
    for e in items or []:
        if not isinstance(e, dict):
            continue
        try:
            path = clean_path(e.get("path"))
        except ToolError:
            bad.append(str(e.get("path"))[:100])
            continue
        if not base.exists(path):
            bad.append(path)
            continue
        line = e.get("line")
        good.append({"path": path, "line": int(line)} if isinstance(line, int | float) and line > 0 else {"path": path})
    return good[:10], bad


def validate_analysis(base: CommitView, a: dict) -> tuple[dict, dict]:
    findings, dropped = [], []
    for f in a.get("findings") or []:
        ev, bad = check_evidence(base, f.get("evidence"))
        item = {"title": _text(f.get("title"), 200), "category": f.get("category") if f.get("category") in CATEGORIES else "tech_debt",
                "severity": f.get("severity") if f.get("severity") in SEVERITIES else "low",
                "detail": _text(f.get("detail"), 2000), "evidence": ev}
        (findings if ev and item["title"] else dropped).append({**item, "unverified_paths": bad} if bad else item)
    comps = []
    for c in a.get("components") or []:
        if isinstance(c, dict):
            try:
                p = clean_path(str(c.get("path", "")).rstrip("/"))
            except ToolError:
                continue
            if base.exists(p) or any(f["path"].startswith(p + "/") for f in base.files()):
                comps.append({"name": _text(c.get("name"), 100), "path": p, "purpose": _text(c.get("purpose"), 500)})
    if not _text(a.get("summary"), 10):
        raise ToolError("summary is required")
    out = {"summary": _text(a.get("summary"), 4000), "architecture": _text(a.get("architecture"), 4000),
           "components": comps[:30], "findings": findings[:40], "test_assessment": _text(a.get("test_assessment"), 2000)}
    return out, {"dropped_findings": len(dropped), "dropped": dropped[:10]}


def validate_suggestions(base: CommitView, payload: dict) -> tuple[list[dict], dict]:
    out, dropped = [], []
    for s in payload.get("suggestions") or []:
        if not isinstance(s, dict):
            continue
        ev, bad = check_evidence(base, s.get("evidence"))
        item = {"title": _text(s.get("title"), 200), "kind": s.get("kind") if s.get("kind") in KINDS else "improvement",
                "rationale": _text(s.get("rationale"), 2000),
                "complexity": s.get("complexity") if s.get("complexity") in COMPLEXITY else "medium",
                "risks": _text(s.get("risks"), 1000), "evidence": ev}
        (out if ev and item["title"] and item["rationale"] else dropped).append(item)
    if not out:
        raise ToolError("no suggestion had a title, a rationale and evidence in files that exist at this commit; "
                        f"rejected: {json.dumps([d['title'] for d in dropped])[:300]}")
    for n, s in enumerate(out[:8], 1):
        s["id"] = f"s{n}"
    return out[:8], {"dropped_suggestions": len(dropped)}


def validate_plan(base: CommitView, p: dict) -> dict:
    files, problems = [], []
    for f in p.get("files") or []:
        if not isinstance(f, dict):
            continue
        try:
            path = clean_path(f.get("path"))
        except ToolError as exc:
            problems.append(str(exc))
            continue
        action = f.get("action")
        if action == "modify" and not base.exists(path):
            problems.append(f"{path} does not exist, so it cannot be modified (use action 'create')")
        elif action == "create" and base.exists(path):
            problems.append(f"{path} already exists (use action 'modify')")
        elif action not in ("modify", "create"):
            problems.append(f"{path}: action must be modify or create")
        elif any(path.startswith(d) for d in WRITE_DENY) or is_secret(path):
            problems.append(f"{path} is a protected path")
        else:
            files.append({"path": path, "action": action, "reason": _text(f.get("reason"), 500)})
    criteria = [_text(c, 500) for c in p.get("acceptance_criteria") or [] if _text(c, 500)]
    subtasks = [_text(c, 500) for c in p.get("subtasks") or [] if _text(c, 500)]
    if not files:
        problems.append("the plan must list at least one file to change")
    if len(files) > MAX_CHANGED_FILES:
        problems.append(f"at most {MAX_CHANGED_FILES} files")
    if not criteria:
        problems.append("acceptance_criteria must not be empty")
    if not _text(p.get("title"), 3):
        problems.append("title is required")
    if problems:
        raise ToolError("plan rejected: " + "; ".join(problems[:8]))
    tests = [{"path": _text(t.get("path"), 300), "description": _text(t.get("description"), 500)}
             for t in p.get("tests") or [] if isinstance(t, dict) and _text(t.get("description"), 500)]
    return {"title": _text(p.get("title"), 200), "summary": _text(p.get("summary"), 4000), "subtasks": subtasks[:30],
            "files": files, "acceptance_criteria": criteria[:30], "tests": tests[:30],
            "risks": [_text(r, 500) for r in p.get("risks") or [] if _text(r, 500)][:15]}


def validate_review(changed: set[str], r: dict) -> dict:
    issues = []
    for i in r.get("issues") or []:
        if isinstance(i, dict) and _text(i.get("comment"), 2000):
            path = str(i.get("path") or "")
            issues.append({"path": path[:300], "line": i.get("line") if isinstance(i.get("line"), int) else None,
                           "severity": i.get("severity") if i.get("severity") in SEVERITIES else "low",
                           "comment": _text(i.get("comment"), 2000), "in_diff": path in changed})
    verdict = r.get("verdict") if r.get("verdict") in ("looks_good", "needs_changes") else "needs_changes"
    return {"verdict": verdict, "summary": _text(r.get("summary"), 3000), "issues": issues[:40], "advisory": True}
