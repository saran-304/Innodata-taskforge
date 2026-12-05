"""Module A - Repository analyzer.

Reads facts from the baseline commit only (``git show`` / ``git ls-tree``),
never from a working tree that might have been edited. Every value in the
report is computed; nothing is typed in by hand.
"""

from __future__ import annotations

import ast
import re
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from taskforge.config import Settings
from taskforge.gitutil import git


def _show(repo: Path, commit: str, path: str) -> str:
    return git(repo, "show", f"{commit}:{path}")


def verify_baseline(repo: Path, commit: str) -> dict:
    kind = git(repo, "cat-file", "-t", commit, check=False)
    if kind != "commit":
        raise RuntimeError(f"baseline commit {commit} not found in {repo}")
    head_info = git(repo, "show", "-s", "--format=%H%n%an%n%aI%n%s", commit).splitlines()
    tags = git(repo, "tag", "--points-at", commit, check=False).split()
    remote = git(repo, "remote", "get-url", "origin", check=False)
    return {
        "commit": head_info[0],
        "requested_commit": commit,
        "matches": head_info[0] == commit,
        "author": head_info[1],
        "date": head_info[2],
        "subject": head_info[3],
        "tags": tags,
        "remote": remote,
    }


def _module_inventory(source: str, module: str) -> dict:
    tree = ast.parse(source)
    functions, classes = [], []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(
                {
                    "name": node.name,
                    "public": not node.name.startswith("_"),
                    "line": node.lineno,
                    "args": [a.arg for a in node.args.args + node.args.kwonlyargs],
                }
            )
        elif isinstance(node, ast.ClassDef):
            methods = [
                n.name
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            init_params: list[str] = []
            for n in node.body:
                if isinstance(n, ast.FunctionDef) and n.name == "__init__":
                    init_params = [
                        a.arg for a in n.args.args + n.args.kwonlyargs if a.arg != "self"
                    ]
            classes.append(
                {
                    "name": node.name,
                    "public": not node.name.startswith("_"),
                    "line": node.lineno,
                    "bases": [ast.unparse(b) for b in node.bases],
                    "methods": methods,
                    "init_params": init_params,
                }
            )
    return {
        "module": module,
        "lines": source.count("\n") + 1,
        "functions": functions,
        "classes": classes,
    }


def _exports(init_source: str) -> list[str]:
    names = []
    for node in ast.parse(init_source).body:
        if isinstance(node, ast.ImportFrom):
            names.extend(alias.asname or alias.name for alias in node.names)
    return sorted(set(names))


def _test_inventory(repo: Path, commit: str, files: list[str]) -> dict:
    per_file = {}
    total = 0
    for path in files:
        if not re.search(r"(^|/)test_[^/]*\.py$", path):
            continue
        src = _show(repo, commit, path)
        count = len(re.findall(r"^\s*(?:async\s+)?def test_", src, flags=re.M))
        per_file[path] = count
        total += count
    return {"test_files": len(per_file), "test_functions": total, "per_file": per_file}


# Extension points: public, overridable hooks that features usually plug into.
EXTENSION_HINTS = {
    "Command": ["invoke", "format_help", "format_options", "parse_args", "make_context"],
    "Group": ["format_commands", "resolve_command", "list_commands", "add_command"],
    "Context": ["invoke", "forward", "exit"],
    "Option": ["get_help_record", "prompt_for_value", "consume_value"],
    "HelpFormatter": ["section", "write_dl", "write_usage"],
    "ParamType": ["convert", "shell_complete"],
}


def analyze(settings: Settings) -> dict:
    repo, commit = settings.baseline_repo, settings.baseline_commit
    baseline = verify_baseline(repo, commit)
    files = git(repo, "ls-tree", "-r", "--name-only", "--full-tree", commit).splitlines()

    pyproject = tomllib.loads(_show(repo, commit, "pyproject.toml"))
    project = pyproject.get("project", {})

    ext = Counter(Path(f).suffix or "(none)" for f in files)
    src_modules = sorted(f for f in files if f.startswith("src/click/") and f.endswith(".py"))
    modules = [
        _module_inventory(_show(repo, commit, f), f[len("src/") : -3].replace("/", "."))
        for f in src_modules
    ]

    class_index = {c["name"]: (m["module"], c) for m in modules for c in m["classes"]}
    extension_points = []
    for cls, hooks in EXTENSION_HINTS.items():
        if cls in class_index:
            module, info = class_index[cls]
            present = [h for h in hooks if h in info["methods"]]
            extension_points.append({"class": cls, "module": module, "hooks": present})

    exports = _exports(_show(repo, commit, "src/click/__init__.py"))
    top_dirs = Counter(f.split("/", 1)[0] if "/" in f else "(root)" for f in files)

    return {
        "schema": "taskforge/repository_analysis/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repository": {
            "name": project.get("name"),
            "version": project.get("version"),
            "url": settings.repo_url,
            "description": project.get("description"),
            "license": (project.get("license") if isinstance(project.get("license"), str) else None),
        },
        "baseline": baseline,
        "language": {
            "primary": "Python",
            "requires_python": project.get("requires-python"),
            "files_by_extension": dict(ext.most_common()),
        },
        "dependencies": {
            "runtime": project.get("dependencies", []),
            "build_system": pyproject.get("build-system", {}),
            "dependency_groups": pyproject.get("dependency-groups", {}),
        },
        "pytest_config": pyproject.get("tool", {}).get("pytest", {}).get("ini_options", {}),
        "structure": {"total_files": len(files), "top_level": dict(top_dirs.most_common())},
        "source": {
            "module_count": len(modules),
            "public_functions": sum(
                1 for m in modules for f in m["functions"] if f["public"]
            ),
            "public_classes": sum(1 for m in modules for c in m["classes"] if c["public"]),
            "exports": exports,
            "modules": modules,
        },
        "tests": _test_inventory(repo, commit, files),
        "existing_capabilities": _existing_capabilities(modules, exports),
        "extension_points": extension_points,
    }


def _existing_capabilities(modules: list[dict], exports: list[str]) -> list[dict]:
    """Facts later used to reject candidates that duplicate existing behaviour."""
    by_name = {m["module"]: m for m in modules}
    caps = []
    for name in ("click.termui", "click.decorators", "click.shell_completion", "click.testing"):
        if name in by_name:
            caps.append(
                {
                    "module": name,
                    "public_functions": [
                        f["name"] for f in by_name[name]["functions"] if f["public"]
                    ],
                }
            )
    option = next(
        (c for m in modules for c in m["classes"] if c["name"] == "Option"), None
    )
    if option:
        caps.append({"class": "Option", "init_params": option["init_params"]})
    caps.append({"exports": exports})
    return caps


def symbol_exists(analysis: dict, name: str) -> bool:
    for module in analysis["source"]["modules"]:
        for item in module["functions"] + module["classes"]:
            if item["name"] == name:
                return True
    return name in analysis["source"]["exports"]
