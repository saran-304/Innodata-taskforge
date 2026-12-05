import re
import ast

from app.repository import REPOSITORY_PATH


def extract_public_symbols(source_root):
    symbols = []

    for file_path in sorted(source_root.rglob("*.py")):
        source = file_path.read_text(
            encoding="utf-8",
            errors="replace",
        )

        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        module = file_path.relative_to(source_root).as_posix()

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    symbols.append({
                        "name": node.name,
                        "kind": "function",
                        "module": module,
                        "line": node.lineno,
                    })

            elif isinstance(node, ast.ClassDef):
                if not node.name.startswith("_"):
                    symbols.append({
                        "name": node.name,
                        "kind": "class",
                        "module": module,
                        "line": node.lineno,
                    })

                for child in node.body:
                    if (
                        isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and not child.name.startswith("_")
                    ):
                        symbols.append({
                            "name": f"{node.name}.{child.name}",
                            "kind": "method",
                            "module": module,
                            "line": child.lineno,
                        })

    return symbols


def collect_test_text(test_root):
    test_files = sorted(test_root.rglob("test_*.py"))
    test_contents = []

    for file_path in test_files:
        try:
            content = file_path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            continue

        test_contents.append({
            "file": file_path.relative_to(test_root).as_posix(),
            "content": content,
        })

    return test_contents


def discover_feature_opportunities():
    source_root = REPOSITORY_PATH / "src"
    test_root = REPOSITORY_PATH / "tests"

    if not source_root.is_dir():
        raise FileNotFoundError("Click source directory was not found")

    if not test_root.is_dir():
        raise FileNotFoundError("Click tests directory was not found")

    symbols = extract_public_symbols(source_root)
    test_files = collect_test_text(test_root)

    results = []

    for symbol in symbols:
        name = symbol["name"].split(".")[-1]
        pattern = re.compile(r"\b" + re.escape(name) + r"\b")

        matching_tests = [
            test["file"]
            for test in test_files
            if pattern.search(test["content"])
        ]

        results.append({
            **symbol,
            "matching_test_files": matching_tests,
            "matching_test_file_count": len(matching_tests),
            "investigation_priority": (
                "review"
                if not matching_tests
                else "has_test_references"
            ),
        })

    review_items = [
        item for item in results
        if item["investigation_priority"] == "review"
    ]

    return {
        "repository": "click",
        "source_symbols_analyzed": len(results),
        "test_files_scanned": len(test_files),
        "symbols_with_test_references": (
            len(results) - len(review_items)
        ),
        "symbols_to_review": len(review_items),
        "important_note": (
            "Text matching is a heuristic. A missing reference does not "
            "prove that a symbol is untested or that a feature is missing."
        ),
        "symbols": results,
    }
