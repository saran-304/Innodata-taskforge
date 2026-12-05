import ast

from app.repository import REPOSITORY_PATH


def get_call_name(node):
    """Convert a function call expression into a readable name."""
    if isinstance(node, ast.Name):
        return node.id

    if isinstance(node, ast.Attribute):
        parent = get_call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr

    return None


class CallCollector(ast.NodeVisitor):
    """Collect calls made directly inside one function."""

    def __init__(self, root):
        self.root = root
        self.calls = []

    def visit_FunctionDef(self, node):
        if node is self.root:
            for child in node.body:
                self.visit(child)

    def visit_AsyncFunctionDef(self, node):
        if node is self.root:
            for child in node.body:
                self.visit(child)

    def visit_Lambda(self, node):
        return

    def visit_Call(self, node):
        name = get_call_name(node.func)

        if name and name not in self.calls:
            self.calls.append(name)

        self.generic_visit(node)


def describe_function(node, class_name=None):
    args = node.args

    argument_names = (
        [arg.arg for arg in args.posonlyargs]
        + [arg.arg for arg in args.args]
    )

    if args.vararg:
        argument_names.append("*" + args.vararg.arg)

    argument_names.extend(arg.arg for arg in args.kwonlyargs)

    if args.kwarg:
        argument_names.append("**" + args.kwarg.arg)

    collector = CallCollector(node)

    for child in node.body:
        collector.visit(child)

    return {
        "name": node.name,
        "class": class_name,
        "line": node.lineno,
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "is_public": not node.name.startswith("_"),
        "arguments": argument_names,
        "calls": collector.calls,
    }


def analyze_module(file_path, source_root):
    source = file_path.read_text(
        encoding="utf-8",
        errors="replace",
    )

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    functions = []
    classes = []
    imports = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(describe_function(node))

        elif isinstance(node, ast.ClassDef):
            methods = []

            for child in node.body:
                if isinstance(
                    child,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    methods.append(
                        describe_function(child, class_name=node.name)
                    )

            classes.append({
                "name": node.name,
                "line": node.lineno,
                "is_public": not node.name.startswith("_"),
                "bases": [
                    ast.unparse(base) for base in node.bases
                ],
                "methods": methods,
            })

        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)

        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")

    return {
        "module": file_path.relative_to(source_root).as_posix(),
        "docstring": ast.get_docstring(tree),
        "functions": functions,
        "classes": classes,
        "imports": imports,
    }


def analyze_code_intelligence():
    source_root = REPOSITORY_PATH / "src"
    modules = []

    for file_path in sorted(source_root.rglob("*.py")):
        result = analyze_module(file_path, source_root)

        if result is not None:
            modules.append(result)

    total_functions = sum(
        len(module["functions"])
        + sum(len(cls["methods"]) for cls in module["classes"])
        for module in modules
    )

    total_classes = sum(
        len(module["classes"]) for module in modules
    )

    public_functions = sum(
        sum(function["is_public"] for function in module["functions"])
        + sum(
            sum(method["is_public"] for method in cls["methods"])
            for cls in module["classes"]
        )
        for module in modules
    )

    return {
        "repository": "click",
        "modules_analyzed": len(modules),
        "total_functions_and_methods": total_functions,
        "total_classes": total_classes,
        "public_functions_and_methods": public_functions,
        "modules": modules,
    }
