"""Deterministic repository indexer.

Facts only: every item it reports carries the file (and line, where there is
one) it was read from. Python is analysed with the ``ast`` module; JavaScript
and TypeScript with regular expressions (marked ``heuristic``). Per-file
results are cached by git blob SHA, so indexing a new commit only analyses the
files whose content changed.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from collections import Counter, defaultdict
from pathlib import PurePosixPath

ANALYZER_VERSION = "1"

LANGUAGES = {
    ".py": "Python", ".pyi": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust",
    ".java": "Java", ".kt": "Kotlin", ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".h": "C",
    ".cc": "C++", ".cpp": "C++", ".hpp": "C++", ".swift": "Swift", ".scala": "Scala", ".sh": "Shell",
    ".bash": "Shell", ".ps1": "PowerShell", ".sql": "SQL", ".html": "HTML", ".css": "CSS", ".scss": "CSS",
    ".vue": "Vue", ".svelte": "Svelte", ".md": "Markdown", ".rst": "reStructuredText", ".toml": "TOML",
    ".yaml": "YAML", ".yml": "YAML", ".json": "JSON", ".ini": "INI", ".cfg": "INI",
}
CODE_LANGS = {"Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "Kotlin", "Ruby", "PHP", "C#", "C",
              "C++", "Swift", "Scala", "Shell", "PowerShell", "Vue", "Svelte"}
CONFIG_NAMES = {"Dockerfile", "Makefile", "docker-compose.yml", "docker-compose.yaml", "tox.ini", "setup.cfg",
                "pyproject.toml", "package.json", "go.mod", "Cargo.toml", ".gitignore", ".gitattributes"}

FRAMEWORKS = {
    # dependency name (lower-case) -> framework label
    "django": "Django", "flask": "Flask", "fastapi": "FastAPI", "starlette": "Starlette", "pydantic": "Pydantic",
    "sqlalchemy": "SQLAlchemy", "celery": "Celery", "pytest": "pytest", "numpy": "NumPy", "pandas": "pandas",
    "torch": "PyTorch", "tensorflow": "TensorFlow", "click": "Click", "typer": "Typer", "aiohttp": "aiohttp",
    "react": "React", "next": "Next.js", "vue": "Vue", "svelte": "Svelte", "@angular/core": "Angular",
    "express": "Express", "@nestjs/core": "NestJS", "jest": "Jest", "vitest": "Vitest", "mocha": "Mocha",
    "typescript": "TypeScript", "vite": "Vite", "webpack": "webpack", "tailwindcss": "Tailwind CSS",
    "github.com/gin-gonic/gin": "Gin", "tokio": "Tokio", "actix-web": "Actix Web", "serde": "Serde",
}


def language_of(path: str) -> str:
    p = PurePosixPath(path)
    if p.name == "Dockerfile" or p.name.startswith("Dockerfile."):
        return "Dockerfile"
    if p.name == "Makefile":
        return "Makefile"
    return LANGUAGES.get(p.suffix.lower(), "")


def kind_of(path: str, language: str) -> str:
    p = PurePosixPath(path)
    parts = [x.lower() for x in p.parts]
    name = p.name.lower()
    if (
        any(x in ("tests", "test", "__tests__", "spec", "testing") for x in parts[:-1])
        or name.startswith("test_") or name.endswith(("_test.py", "_test.go", ".test.js", ".test.ts", ".test.tsx",
                                                      ".spec.js", ".spec.ts", ".spec.tsx", "_spec.rb"))
        or name == "conftest.py"
    ):
        return "test" if language in CODE_LANGS else "test-data"
    if language in ("Markdown", "reStructuredText") or (parts and parts[0] in ("docs", "doc")):
        return "doc"
    if p.name in CONFIG_NAMES or language in ("TOML", "YAML", "INI", "JSON", "Dockerfile", "Makefile"):
        return "config"
    if language in CODE_LANGS:
        return "source"
    return "other"


# ------------------------------------------------------------------ per-file analysis


def _complexity(node: ast.AST) -> int:
    n = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith,
                              ast.ExceptHandler, ast.IfExp, ast.comprehension, ast.Match)):
            n += 1
        elif isinstance(child, ast.BoolOp):
            n += len(child.values) - 1
    return n


def _call_name(node: ast.Call) -> str:
    f = node.func
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    return ".".join(reversed(parts))


def analyze_python(text: str) -> dict:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        return {"parse_error": f"{type(exc).__name__}: {exc}"[:200], "functions": [], "classes": [], "imports": [], "findings": []}
    functions, classes, imports, findings = [], [], [], []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import):
                imports += [{"module": a.name, "line": node.lineno} for a in node.names]
            else:
                mod = ("." * node.level) + (node.module or "")
                imports.append({"module": mod, "names": [a.name for a in node.names][:20], "line": node.lineno})
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append({"rule": "bare-except", "severity": "medium", "line": node.lineno,
                             "message": "bare `except:` also catches KeyboardInterrupt and SystemExit"})
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            if name in ("eval", "exec"):
                findings.append({"rule": "dynamic-exec", "severity": "high", "line": node.lineno,
                                 "message": f"`{name}()` executes dynamic code"})
            elif name.startswith("subprocess.") and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True:
                findings.append({"rule": "shell-true", "severity": "high", "line": node.lineno,
                                 "message": f"`{name}(..., shell=True)` passes input through a shell"})
            elif name in ("pickle.loads", "pickle.load", "marshal.loads"):
                findings.append({"rule": "unsafe-deserialization", "severity": "high", "line": node.lineno,
                                 "message": f"`{name}` on untrusted data can execute code"})
            elif name == "yaml.load" and "Loader" not in kw:
                findings.append({"rule": "yaml-load", "severity": "medium", "line": node.lineno,
                                 "message": "`yaml.load` without an explicit Loader"})
            elif name in ("os.system", "os.popen"):
                findings.append({"rule": "os-shell", "severity": "medium", "line": node.lineno,
                                 "message": f"`{name}` runs a shell command"})
    for node in tree.body:
        targets = [node]
        if isinstance(node, ast.ClassDef):
            methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            classes.append({"name": node.name, "line": node.lineno, "end_line": getattr(node, "end_lineno", node.lineno),
                            "methods": [m.name for m in methods][:60], "bases": [ast.unparse(b)[:60] for b in node.bases][:5]})
            targets = methods
        for fn in targets:
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = getattr(fn, "end_lineno", fn.lineno) - fn.lineno + 1
                cx = _complexity(fn)
                qual = f"{node.name}.{fn.name}" if isinstance(node, ast.ClassDef) else fn.name
                functions.append({"name": qual, "line": fn.lineno, "end_line": fn.lineno + length - 1,
                                  "complexity": cx, "length": length, "async": isinstance(fn, ast.AsyncFunctionDef),
                                  "public": not fn.name.startswith("_")})
                if cx >= 20:
                    findings.append({"rule": "high-complexity", "severity": "low", "line": fn.lineno,
                                     "message": f"`{qual}` has cyclomatic complexity {cx}"})
                if length >= 150:
                    findings.append({"rule": "long-function", "severity": "low", "line": fn.lineno,
                                     "message": f"`{qual}` is {length} lines long"})
    return {"functions": functions[:500], "classes": classes[:200], "imports": imports[:300], "findings": findings[:100]}


JS_FUNC = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*)\s*\(", re.M)
JS_CLASS = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)
JS_ARROW = re.compile(r"^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>", re.M)
JS_IMPORT = re.compile(r"""(?:import\s[^'"]*?from\s*|import\s*\(\s*|require\s*\(\s*)['"]([^'"]+)['"]""")


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def analyze_js(text: str) -> dict:
    functions = [{"name": m.group(1), "line": _line_of(text, m.start())} for rx in (JS_FUNC, JS_ARROW) for m in rx.finditer(text)]
    classes = [{"name": m.group(1), "line": _line_of(text, m.start())} for m in JS_CLASS.finditer(text)]
    imports = [{"module": m.group(1), "line": _line_of(text, m.start())} for m in JS_IMPORT.finditer(text)]
    findings = []
    for rx, rule, sev, msg in (
        (re.compile(r"\beval\s*\("), "dynamic-exec", "high", "`eval()` executes dynamic code"),
        (re.compile(r"\.innerHTML\s*="), "inner-html", "medium", "assignment to `innerHTML` (XSS risk if data is untrusted)"),
        (re.compile(r"child_process['\"]?\)?\.?\s*\.?(exec|execSync)\s*\("), "shell-exec", "high", "`child_process.exec` runs a shell"),
        (re.compile(r"dangerouslySetInnerHTML"), "inner-html", "medium", "`dangerouslySetInnerHTML` used"),
    ):
        for m in rx.finditer(text):
            findings.append({"rule": rule, "severity": sev, "line": _line_of(text, m.start()), "message": msg})
    return {"heuristic": True, "functions": functions[:500], "classes": classes[:200], "imports": imports[:300],
            "findings": findings[:100]}


TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b")


def analyze_blob(path: str, language: str, data: bytes) -> dict:
    """Content analysis for one file. Binary files return {"binary": True}."""
    if b"\0" in data[:8000]:
        return {"binary": True, "lines": 0}
    text = data.decode("utf-8", "replace")
    out: dict = {"lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0)}
    if language == "Python":
        out.update(analyze_python(text))
    elif language in ("JavaScript", "TypeScript", "Vue", "Svelte"):
        out.update(analyze_js(text))
    todos = [(_line_of(text, m.start())) for m in TODO_RE.finditer(text)]
    if todos:
        out["todo_lines"] = todos[:50]
    return out


# ------------------------------------------------------------------ manifests


def _req_name(spec: str) -> str:
    return re.split(r"[\s<>=!~;\[@]", spec.strip(), maxsplit=1)[0].lower()


def parse_manifest(path: str, text: str) -> list[dict]:
    """Dependencies declared in a manifest, each with its file and line."""
    name = PurePosixPath(path).name
    deps: list[dict] = []
    lines = text.splitlines()

    def line_of(needle: str) -> int:
        for i, line in enumerate(lines, 1):
            if needle in line:
                return i
        return 0

    try:
        if re.fullmatch(r"requirements.*\.txt", name):
            for i, line in enumerate(lines, 1):
                s = line.split("#", 1)[0].strip()
                if s and not s.startswith(("-", "git+", "http")):
                    deps.append({"ecosystem": "pypi", "name": _req_name(s), "spec": s[:120], "file": path, "line": i})
        elif name == "pyproject.toml":
            data = tomllib.loads(text)
            project = data.get("project", {})
            for s in project.get("dependencies", []) or []:
                deps.append({"ecosystem": "pypi", "name": _req_name(s), "spec": s[:120], "file": path, "line": line_of(s)})
            for group, items in (project.get("optional-dependencies") or {}).items():
                for s in items:
                    deps.append({"ecosystem": "pypi", "name": _req_name(s), "spec": s[:120], "file": path,
                                 "line": line_of(s), "group": group})
            for group, items in (data.get("dependency-groups") or {}).items():
                for s in items:
                    if isinstance(s, str):
                        deps.append({"ecosystem": "pypi", "name": _req_name(s), "spec": s[:120], "file": path,
                                     "line": line_of(s), "group": group})
            poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}
            for dep, spec in poetry.items():
                if dep.lower() != "python":
                    deps.append({"ecosystem": "pypi", "name": dep.lower(), "spec": str(spec)[:120], "file": path, "line": line_of(dep)})
        elif name == "package.json":
            data = json.loads(text)
            for section in ("dependencies", "devDependencies", "peerDependencies"):
                for dep, spec in (data.get(section) or {}).items():
                    deps.append({"ecosystem": "npm", "name": dep.lower(), "spec": str(spec)[:120], "file": path,
                                 "line": line_of(f'"{dep}"'), "group": section})
        elif name == "go.mod":
            for i, line in enumerate(lines, 1):
                m = re.match(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+(v[\w.\-+]+)", line)
                if m and not line.strip().startswith("module"):
                    deps.append({"ecosystem": "go", "name": m.group(1).lower(), "spec": m.group(2), "file": path, "line": i})
        elif name == "Cargo.toml":
            data = tomllib.loads(text)
            for section in ("dependencies", "dev-dependencies"):
                for dep, spec in (data.get(section) or {}).items():
                    deps.append({"ecosystem": "cargo", "name": dep.lower(), "spec": json.dumps(spec)[:120], "file": path,
                                 "line": line_of(dep), "group": section})
    except (ValueError, tomllib.TOMLDecodeError) as exc:
        return [{"parse_error": f"{type(exc).__name__}: {exc}"[:200], "file": path}]
    return deps


MANIFEST_RE = re.compile(r"(^|/)(requirements[^/]*\.txt|pyproject\.toml|package\.json|go\.mod|Cargo\.toml)$")


def is_manifest(path: str) -> bool:
    return bool(MANIFEST_RE.search(path)) and "node_modules/" not in path


def entry_points(path: str, text: str) -> list[dict]:
    name = PurePosixPath(path).name
    out = []
    try:
        if name == "pyproject.toml":
            scripts = tomllib.loads(text).get("project", {}).get("scripts", {}) or {}
            out += [{"kind": "console-script", "name": k, "target": v, "file": path} for k, v in scripts.items()]
        elif name == "package.json":
            data = json.loads(text)
            if data.get("main"):
                out.append({"kind": "npm-main", "target": data["main"], "file": path})
            bins = data.get("bin")
            if isinstance(bins, str):
                out.append({"kind": "npm-bin", "target": bins, "file": path})
            elif isinstance(bins, dict):
                out += [{"kind": "npm-bin", "name": k, "target": v, "file": path} for k, v in bins.items()]
            for k in ("start", "dev", "build", "test"):
                if (data.get("scripts") or {}).get(k):
                    out.append({"kind": f"npm-script:{k}", "target": data["scripts"][k][:120], "file": path})
    except (ValueError, tomllib.TOMLDecodeError):
        pass
    return out


# ------------------------------------------------------------------ repository summary


def _module_name(path: str) -> str | None:
    p = PurePosixPath(path)
    if p.suffix != ".py":
        return None
    parts = list(p.with_suffix("").parts)
    if parts and parts[0] in ("src", "lib") and len(parts) > 1:
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else None


def summarize(files: list[dict], analyses: dict[str, dict], manifests: dict[str, str]) -> dict:
    """Build the repository intelligence report from file metadata and blob analyses.

    ``files``: [{path, blob, size, language, kind}]; ``analyses``: blob sha -> analysis;
    ``manifests``: path -> text of dependency manifests.
    """
    lang_bytes, lang_files = Counter(), Counter()
    kinds = Counter()
    for f in files:
        kinds[f["kind"]] += 1
        if f["language"]:
            lang_bytes[f["language"]] += f["size"]
            lang_files[f["language"]] += 1
    code_total = sum(v for k, v in lang_bytes.items() if k in CODE_LANGS) or 1
    languages = [
        {"language": k, "bytes": v, "files": lang_files[k], "share": round(v / code_total, 4)}
        for k, v in lang_bytes.most_common() if k in CODE_LANGS
    ]

    deps, eps, manifest_errors = [], [], []
    for path, text in sorted(manifests.items()):
        for d in parse_manifest(path, text):
            (manifest_errors if "parse_error" in d else deps).append(d)
        eps += entry_points(path, text)
    frameworks = {}
    for d in deps:
        label = FRAMEWORKS.get(d["name"])
        if label and label not in frameworks:
            frameworks[label] = {"framework": label, "evidence": {"file": d["file"], "line": d["line"], "dependency": d["name"]}}
    for f in files:
        if PurePosixPath(f["path"]).name == "__main__.py":
            eps.append({"kind": "python-main", "target": f["path"], "file": f["path"]})

    # Python module graph (internal imports only) -> fan-in = "most depended-on" modules
    by_module = {}
    for f in files:
        mod = _module_name(f["path"]) if f["language"] == "Python" else None
        if mod:
            by_module[mod] = f["path"]
    fan_in: Counter = Counter()
    imported_by_tests: set[str] = set()
    edges = set()
    for f in files:
        if f["language"] != "Python":
            continue
        a = analyses.get(f["blob"]) or {}
        src_mod = _module_name(f["path"]) or ""
        for imp in a.get("imports", []):
            target = imp["module"]
            if target.startswith("."):
                level = len(target) - len(target.lstrip("."))
                base = src_mod.split(".")
                if not PurePosixPath(f["path"]).name == "__init__.py":
                    base = base[:-1]
                base = base[: len(base) - (level - 1)] if level > 1 else base
                target = ".".join(base + ([target.lstrip(".")] if target.lstrip(".") else []))
            candidates = [target] + [f"{target}.{n}" for n in imp.get("names", [])]
            for cand in candidates:
                hit = None
                parts = cand.split(".")
                while parts:
                    name = ".".join(parts)
                    if name in by_module:
                        hit = name
                        break
                    parts.pop()
                if hit and by_module[hit] != f["path"]:
                    edges.add((f["path"], by_module[hit]))
                    if f["kind"] == "test":
                        imported_by_tests.add(by_module[hit])
    for _src, dst in edges:
        fan_in[dst] += 1
    important = [{"file": p, "imported_by": n} for p, n in fan_in.most_common(15)]

    functions, findings = [], []
    symbol_counts = Counter()
    test_functions = 0
    for f in files:
        a = analyses.get(f["blob"]) or {}
        for fn in a.get("functions", []):
            symbol_counts["functions"] += 1
            if f["kind"] == "test" and fn["name"].split(".")[-1].startswith("test"):
                test_functions += 1
            if "complexity" in fn:
                functions.append({"file": f["path"], **fn})
        symbol_counts["classes"] += len(a.get("classes", []))
        for fd in a.get("findings", []):
            findings.append({"file": f["path"], **fd})
        if a.get("parse_error"):
            findings.append({"file": f["path"], "rule": "parse-error", "severity": "low", "line": 0, "message": a["parse_error"]})
    sev = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda x: (sev.get(x["severity"], 3), x["file"], x.get("line", 0)))
    complex_fns = sorted(functions, key=lambda x: -x["complexity"])[:15]

    py_sources = [f["path"] for f in files if f["language"] == "Python" and f["kind"] == "source"
                  and not f["path"].endswith("__init__.py")]
    untested = [p for p in py_sources if p not in imported_by_tests]
    test_files = [f["path"] for f in files if f["kind"] == "test"]
    test_frameworks = sorted({fw["framework"] for fw in frameworks.values() if fw["framework"] in ("pytest", "Jest", "Vitest", "Mocha")}
                             | ({"pytest"} if any(PurePosixPath(p).name == "conftest.py" for p in test_files) else set()))

    top_dirs: dict[str, Counter] = defaultdict(Counter)
    for f in files:
        top = f["path"].split("/", 1)[0] if "/" in f["path"] else "(root)"
        top_dirs[top][f["kind"]] += 1
    directories = sorted(
        ({"dir": d, "files": sum(c.values()), "by_kind": dict(c)} for d, c in top_dirs.items()),
        key=lambda x: -x["files"],
    )[:40]
    largest = sorted((f for f in files if f["kind"] == "source"), key=lambda f: -f["size"])[:10]

    improvement_areas = []
    if py_sources and untested:
        improvement_areas.append({
            "area": "test coverage",
            "evidence": f"{len(untested)} of {len(py_sources)} Python source modules are not imported by any test file",
            "files": untested[:10], "basis": "static import graph (not measured coverage)"})
    for fd in [x for x in findings if x["severity"] == "high"][:5]:
        improvement_areas.append({"area": "risky code path", "evidence": fd["message"], "files": [f"{fd['file']}:{fd['line']}"],
                                  "basis": f"static rule {fd['rule']}"})
    for fn in complex_fns[:3]:
        if fn["complexity"] >= 20:
            improvement_areas.append({"area": "refactoring", "evidence": f"`{fn['name']}` has complexity {fn['complexity']}",
                                      "files": [f"{fn['file']}:{fn['line']}"], "basis": "AST cyclomatic complexity"})

    return {
        "analyzer_version": ANALYZER_VERSION,
        "files_by_kind": dict(kinds),
        "languages": languages,
        "frameworks": list(frameworks.values()),
        "dependencies": deps[:1000],
        "dependency_count": len(deps),
        "manifest_errors": manifest_errors,
        "entry_points": eps[:50],
        "directories": directories,
        "symbols": dict(symbol_counts),
        "tests": {
            "test_files": len(test_files),
            "test_functions": test_functions,
            "frameworks": test_frameworks,
            "coverage": "not measured (requires running the test suite in an isolated runner; planned)",
            "python_modules_without_test_import": untested[:100],
            "python_source_modules": len(py_sources),
        },
        "architecture": {
            "important_modules": important,
            "internal_import_edges": len(edges),
            "largest_source_files": [{"file": f["path"], "bytes": f["size"]} for f in largest],
        },
        "complex_functions": complex_fns,
        "risks": {"findings": findings[:300], "counts": dict(Counter(f["severity"] for f in findings)),
                  "basis": "static rules on the AST / source text; review before acting"},
        "improvement_areas": improvement_areas,
    }
