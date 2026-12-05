"""Deterministic checks of the baseline source used for novelty / existence evidence.

A probe never looks at a working tree: it reads blobs of the baseline commit.
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

from taskforge.gitutil import git

ABSENT_TYPES = {"file_absent", "text_absent", "symbol_absent", "init_param_absent"}
PRESENT_TYPES = {"file_present", "text_present", "symbol_present", "init_param_present"}


@lru_cache(maxsize=None)
def _files(repo: str, commit: str) -> tuple[str, ...]:
    return tuple(git(Path(repo), "ls-tree", "-r", "--name-only", "--full-tree", commit).splitlines())


@lru_cache(maxsize=None)
def _blob(repo: str, commit: str, path: str) -> str:
    return git(Path(repo), "show", f"{commit}:{path}")


def _paths_under(repo: Path, commit: str, prefix: str) -> list[str]:
    files = _files(str(repo), commit)
    if prefix in files:
        return [prefix]
    prefix = prefix.rstrip("/") + "/"
    return [f for f in files if f.startswith(prefix) and f.endswith(".py")]


def _top_level_symbols(source: str) -> set[str]:
    names = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names


def _init_params(source: str, cls: str) -> list[str] | None:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                    return [a.arg for a in item.args.args + item.args.kwonlyargs]
            return []
    return None


def evaluate(probe: dict, repo: Path, commit: str) -> dict:
    """Return ``{"probe", "holds", "evidence"}``. ``holds`` is the probe's claim being true."""
    kind = probe["type"]
    base = kind.rsplit("_", 1)[0]
    want_present = kind in PRESENT_TYPES
    if kind not in ABSENT_TYPES | PRESENT_TYPES:
        raise ValueError(f"unknown probe type {kind!r}")

    found = False
    evidence = ""
    if base == "file":
        found = probe["path"] in _files(str(repo), commit)
        evidence = f"{probe['path']} {'exists' if found else 'does not exist'} at baseline"
    elif base == "text":
        for path in _paths_under(repo, commit, probe["path"]):
            src = _blob(str(repo), commit, path)
            if probe["pattern"] in src:
                line = src[: src.index(probe["pattern"])].count("\n") + 1
                found, evidence = True, f"{probe['pattern']!r} found in {path}:{line}"
                break
        else:
            evidence = f"{probe['pattern']!r} not found under {probe['path']}"
    elif base == "symbol":
        src = _blob(str(repo), commit, probe["path"])
        found = probe["symbol"] in _top_level_symbols(src)
        evidence = f"top-level {probe['symbol']!r} {'defined' if found else 'not defined'} in {probe['path']}"
    elif base == "init_param":
        params = _init_params(_blob(str(repo), commit, probe["path"]), probe["class"])
        if params is None:
            raise ValueError(f"class {probe['class']} not found in {probe['path']}")
        found = probe["param"] in params
        evidence = f"{probe['class']}.__init__ {'accepts' if found else 'has no'} parameter {probe['param']!r}"

    holds = found if want_present else not found
    return {"probe": probe, "holds": holds, "evidence": evidence}
