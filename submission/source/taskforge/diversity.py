"""Module C - Task variation engine.

Compares tasks on five dimensions, each from different evidence:

1. objective      - TF-IDF cosine of title + problem + proposed behaviour
2. behaviour      - Jaccard of behaviour keywords and instruction tokens
3. acceptance     - TF-IDF cosine of acceptance criteria
4. implementation - Jaccard of (file, touched symbol) pairs from the reference patch
5. tests          - Jaccard of Click APIs exercised by the feature tests (AST)

A pair is "too similar" when the mean exceeds MEAN_THRESHOLD or any two
dimensions exceed DIM_THRESHOLD. Different titles alone never make a task distinct.
"""

from __future__ import annotations

import ast
import itertools
from pathlib import Path

from taskforge.reference import changed_files, touched_symbols
from taskforge.similarity import jaccard, tfidf_cosine_matrix, tokens

DIMENSIONS = ["objective", "behaviour", "acceptance", "implementation", "tests"]
MEAN_THRESHOLD = 0.35
DIM_THRESHOLD = 0.5


def tested_apis(test_file: Path) -> set[str]:
    """Attributes used on the ``click`` module or on objects built from it."""
    tree = ast.parse(test_file.read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "click":
            names.add(f"click.{node.attr}")
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("click"):
            names.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(f"kw:{node.arg}")
    # Ubiquitous test scaffolding says nothing about the feature.
    return names - {"click.command", "click.echo", "click.option", "click.testing.CliRunner",
                    "click.group", "click.argument", "click.pass_context"}


def task_features(spec: dict, source_dir: Path) -> dict:
    patch = (source_dir / "reference.patch").read_text(encoding="utf-8")
    instruction = (source_dir / "instruction.md").read_text(encoding="utf-8-sig")
    impl = {f"{f}:{s}" for f in changed_files(patch) for s in touched_symbols(patch)} or set(changed_files(patch))
    return {
        "slug": spec["slug"],
        "objective": " ".join([spec["title"], spec.get("problem", ""), spec.get("proposed_behavior", "")]),
        "behaviour": set(spec.get("behavior_keywords", [])) | set(tokens(instruction)),
        "acceptance": " ".join(spec.get("acceptance_criteria", [])),
        "implementation": impl,
        "tests": tested_apis(source_dir / "tests" / "test_outputs.py"),
        "files": changed_files(patch),
    }


def pairwise(features: list[dict]) -> list[dict]:
    obj = tfidf_cosine_matrix([f["objective"] for f in features])
    acc = tfidf_cosine_matrix([f["acceptance"] for f in features])
    out = []
    for i, j in itertools.combinations(range(len(features)), 2):
        a, b = features[i], features[j]
        dims = {
            "objective": round(obj[i][j], 3),
            "behaviour": round(jaccard(a["behaviour"], b["behaviour"]), 3),
            "acceptance": round(acc[i][j], 3),
            "implementation": round(jaccard(a["implementation"], b["implementation"]), 3),
            "tests": round(jaccard(a["tests"], b["tests"]), 3),
        }
        mean = round(sum(dims.values()) / len(dims), 3)
        high = [d for d, v in dims.items() if v > DIM_THRESHOLD]
        out.append(
            {
                "a": a["slug"],
                "b": b["slug"],
                "dimensions": dims,
                "mean": mean,
                "dimensions_over_threshold": high,
                "too_similar": mean > MEAN_THRESHOLD or len(high) >= 2,
                "shared_files": sorted(set(a["files"]) & set(b["files"])),
            }
        )
    return out


def select(order: list[str], pairs: list[dict], limit: int) -> tuple[list[str], dict[str, str]]:
    """Greedy selection in priority order, skipping tasks too similar to a chosen one."""
    similar = {}
    for p in pairs:
        if p["too_similar"]:
            similar.setdefault(p["a"], set()).add(p["b"])
            similar.setdefault(p["b"], set()).add(p["a"])
    chosen: list[str] = []
    skipped: dict[str, str] = {}
    for slug in order:
        if len(chosen) >= limit:
            skipped[slug] = "limit reached"
            continue
        clash = sorted(similar.get(slug, set()) & set(chosen))
        if clash:
            skipped[slug] = f"too similar to {clash}"
        else:
            chosen.append(slug)
    return chosen, skipped
