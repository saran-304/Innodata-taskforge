import ast

from app.repository import REPOSITORY_PATH


def discover_code_structure():
    source_root = REPOSITORY_PATH / "src"
    inventory = []

    for file_path in sorted(source_root.rglob("*.py")):
        source = file_path.read_text(
            encoding="utf-8",
            errors="replace",
        )

        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        functions = []
        classes = []

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(node.name)

            elif isinstance(node, ast.ClassDef):
                classes.append(node.name)

        inventory.append({
            "module": str(file_path.relative_to(source_root)),
            "functions": functions,
            "classes": classes,
        })

    return {
        "repository": "click",
        "modules_analyzed": len(inventory),
        "inventory": inventory,
    }
