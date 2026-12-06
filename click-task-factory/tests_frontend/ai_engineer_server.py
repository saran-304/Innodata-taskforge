"""TEST-ONLY server for the browser tests (tests_frontend/ai_engineer_ui.js, tests_frontend/factory_ui.js).

Starts the real DEVFACTORY app (in-process worker, throw-away SQLite database and data directory)
with the Gemini SDK's HTTP client replaced by a simulated Gemini endpoint. The real google-genai SDK
still builds and parses every request; only the network hop to Google is replaced, by a responder
that chooses a function call from the tools each request declares. Everything else is real: git,
indexing, tool execution, the Docker test sandbox, approvals.

For the task factory the simulated model writes three different tasks for the small calc repository the
browser test creates; one of them first submits tests that already pass on the starting commit, so the
server's NOP check rejects it and the repair round is exercised. Every validation verdict still comes from
the real Docker sandbox.

Never use this to serve real users: it refuses to start when TASKFORGE_ENV=production.
Usage: python tests_frontend/ai_engineer_server.py [port]   (DEVFACTORY_DEMO_MODE=1 for the local demo sign-in)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

if os.environ.get("TASKFORGE_ENV") == "production":
    sys.exit("refusing to start the test server with TASKFORGE_ENV=production")

FACTORY = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(FACTORY), str(FACTORY / "backend")]
data = Path(tempfile.mkdtemp(prefix="df-ai-ui-"))
os.environ.update({
    "TASKFORGE_DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data / 'ui.db'}", "TASKFORGE_INPROCESS_WORKER": "1",
    "TASKFORGE_ALLOW_LOCAL_REPOS": "1", "TASKFORGE_AUTO_MIGRATE": "1", "GEMINI_MIN_INTERVAL_S": "0",
    "TASKFORGE_JOBS_FILE": str(data / "jobs.json"),
})
os.environ.setdefault("DEVFACTORY_SANDBOX_TIMEOUT_S", "300")
for name in ("GEMINI_API_KEY", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "TASKFORGE_SECRET_KEY"):
    os.environ.pop(name, None)

import httpx  # noqa: E402

from app.saas import gemini  # noqa: E402

NEW_CALC = '"""Tiny calculator."""\n\n\ndef add(a, b):\n    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n'
NEW_TEST = ("from calc import add, subtract\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
            "def test_subtract():\n    assert subtract(5, 3) == 2\n")


def _reply(parts):
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30}}


def _call(name, **args):
    return {"functionCall": {"name": name, "args": args}}


BASE = '"""Tiny calculator."""\n\n\ndef add(a, b):\n    return a + b\n'
FACTORY_TASKS = {
    "Add clamp() to limit a value to a range": {
        "category": "feature", "difficulty": "easy",
        "summary": "Add clamp(value, low, high) that limits a number to [low, high] and rejects inverted bounds.",
        "source": ('"""Tiny calculator."""\n\n\ndef _check_bounds(low, high):\n    if low > high:\n'
                   '        raise ValueError("low must not be greater than high")\n\n\ndef add(a, b):\n    return a + b\n\n\n'
                   'def clamp(value, low, high):\n    """Limit value to the range [low, high]."""\n    _check_bounds(low, high)\n'
                   '    return max(low, min(value, high))\n'),
        "test_path": "tests/test_clamp.py",
        "tests": ('import pytest\n\nfrom calc import clamp\n\n\ndef test_inside_range():\n    assert clamp(5, 0, 10) == 5\n\n\n'
                  'def test_below_range():\n    assert clamp(-3, 0, 10) == 0\n\n\ndef test_above_range():\n    assert clamp(42, 0, 10) == 10\n\n\n'
                  'def test_invalid_bounds():\n    with pytest.raises(ValueError):\n        clamp(1, 5, 0)\n'),
        "acs": [("Values inside the range are returned unchanged", ["test_inside_range"]),
                ("Values outside the range are limited to the nearest bound", ["test_below_range", "test_above_range"]),
                ("Inverted bounds raise ValueError", ["test_invalid_bounds"])],
        "interface": "calc.clamp(value, low, high) -> number",
    },
    "Add divide() with a clear zero-division error": {
        "category": "error-handling", "difficulty": "easy",
        "summary": "Add divide(a, b) returning a / b, raising ValueError('cannot divide by zero') when b is 0.",
        "source": BASE + '\n\ndef divide(a, b):\n    if b == 0:\n        raise ValueError("cannot divide by zero")\n    return a / b\n',
        "test_path": "tests/test_divide.py",
        "tests": ('import pytest\n\nfrom calc import divide\n\n\ndef test_divides():\n    assert divide(6, 3) == 2\n\n\n'
                  'def test_fraction():\n    assert divide(1, 4) == 0.25\n\n\ndef test_zero_raises_value_error():\n'
                  '    with pytest.raises(ValueError, match="cannot divide by zero"):\n        divide(1, 0)\n'),
        "acs": [("divide returns the quotient", ["test_divides", "test_fraction"]),
                ("Dividing by zero raises ValueError with a clear message", ["test_zero_raises_value_error"])],
        "interface": "calc.divide(a, b) -> float; raises ValueError('cannot divide by zero') when b == 0",
    },
    "Add mean() for the average of numbers": {
        "category": "enhancement", "difficulty": "medium",
        "summary": "Add mean(values) returning the arithmetic mean of any iterable of numbers; an empty input raises ValueError.",
        "source": BASE + ('\n\ndef mean(values):\n    items = list(values)\n    if not items:\n'
                          '        raise ValueError("mean() of an empty sequence")\n    return sum(items) / len(items)\n'),
        "test_path": "tests/test_mean.py",
        "tests": ('import pytest\n\nfrom calc import mean\n\n\ndef test_mean_of_list():\n    assert mean([1, 2, 3]) == 2\n\n\n'
                  'def test_mean_of_generator():\n    assert mean(x for x in (2, 4)) == 3\n\n\ndef test_single_value():\n'
                  '    assert mean([2.5]) == 2.5\n\n\ndef test_empty_raises():\n    with pytest.raises(ValueError):\n        mean([])\n'),
        "weak_tests": ('from calc import add\n\n\ndef test_mean_of_list():\n    assert add(1, 2) == 3\n\n\n'
                       'def test_mean_of_generator():\n    assert add(2, 2) == 4\n\n\ndef test_single_value():\n    assert add(0, 2.5) == 2.5\n\n\n'
                       'def test_empty_raises():\n    assert add(0, 0) == 0\n'),
        "acs": [("mean returns the arithmetic mean of a list or any iterable", ["test_mean_of_list", "test_mean_of_generator", "test_single_value"]),
                ("An empty input raises ValueError", ["test_empty_raises"])],
        "interface": "calc.mean(values: Iterable[float]) -> float",
    },
}


def _factory(body: dict, tools: list, done: list, names: list) -> dict:
    texts = [p.get("text", "") for c in body.get("contents", []) if c.get("role") == "user" for p in c.get("parts", []) if "text" in p]
    first = texts[0] if texts else ""
    if "submit_task_candidates" in tools:
        if "read_file" not in names:
            return _reply([_call("read_file", path="calc.py")])
        return _reply([_call("submit_task_candidates", candidates=[
            {"title": title, "category": t["category"], "summary": t["summary"], "difficulty": t["difficulty"],
             "motivation": "A calculator module is expected to offer this; calc.py only has add().",
             "testability": "Pure functions: pytest asserts on return values and raised exceptions.",
             "evidence": [{"path": "calc.py", "line": 4}]} for title, t in FACTORY_TASKS.items()])])
    title = next((k for k in FACTORY_TASKS if k in first), next(iter(FACTORY_TASKS)))
    t = FACTORY_TASKS[title]
    repair = "did NOT pass" in first
    if "write_file" not in names:
        if repair:
            return _reply([_call("write_file", path=t["test_path"], content=t["tests"])])
        tests = t.get("weak_tests", t["tests"])
        return _reply([_call("read_file", path="calc.py"), _call("write_file", path="calc.py", content=t["source"]),
                       _call("write_file", path=t["test_path"], content=tests)])
    if "run_tests" not in names and not repair:
        return _reply([_call("run_tests", selectors=[t["test_path"]])])
    return _reply([_call("submit_task", title=title,
                         problem_statement=f"calc.py offers only add(). {t['summary']} The function must be importable from "
                                           "the calc module and follow its existing style.",
                         requirements=[ac for ac, _ in t["acs"]] + ["Existing behaviour of add() does not change"],
                         acceptance_criteria=[{"id": f"AC{i + 1}", "text": ac, "tests": tests}
                                              for i, (ac, tests) in enumerate(t["acs"])],
                         constraints=["Standard library only", "Do not change existing tests"],
                         expected_behavior=t["summary"], interface=t["interface"], feature_test_file=t["test_path"],
                         difficulty=t["difficulty"], category=t["category"], tags=["calc", t["category"]])])


def respond(body: dict) -> dict:
    tools = [d["name"] for t in body.get("tools", []) for d in t.get("functionDeclarations", [])]
    done = [p["functionResponse"] for c in body.get("contents", []) for p in c.get("parts", []) if "functionResponse" in p]
    names = [d["name"] for d in done]
    if not tools:
        return _reply([{"text": "ok"}])
    if "submit_task_candidates" in tools or "submit_task" in tools:
        return _factory(body, tools, done, names)
    if "submit_analysis" in tools:
        if "read_file" not in names:
            return _reply([_call("repo_overview"), _call("read_file", path="calc.py")])
        return _reply([_call("submit_analysis", summary="A small Python calculator module (calc.py) with a pytest suite.",
                             architecture="One module, calc.py, imported by tests/test_calc.py.",
                             components=[{"name": "calc", "path": "calc.py", "purpose": "arithmetic helpers"}],
                             findings=[{"title": "Only addition is implemented", "category": "tech_debt", "severity": "low",
                                        "detail": "calc.py defines add() only.", "evidence": [{"path": "calc.py", "line": 4}]}],
                             test_assessment="One test covers add().")])
    if "submit_suggestions" in tools:
        return _reply([_call("submit_suggestions", suggestions=[
            {"title": "Add subtract()", "kind": "feature", "rationale": "A calculator with only add() is incomplete.",
             "complexity": "low", "risks": "None significant.", "evidence": [{"path": "calc.py", "line": 4}]}])])
    if "submit_plan" in tools:
        return _reply([_call("submit_plan", title="Add subtract to calc", summary="Add subtract(a, b) and a test.",
                             subtasks=["Implement subtract", "Test subtract"],
                             files=[{"path": "calc.py", "action": "modify", "reason": "new function"},
                                    {"path": "tests/test_calc.py", "action": "modify", "reason": "new test"}],
                             acceptance_criteria=["subtract(5, 3) returns 2", "existing tests still pass"],
                             tests=[{"path": "tests/test_calc.py", "description": "test_subtract"}], risks=["none"])])
    if "finish_implementation" in tools:
        if "write_file" not in names:
            return _reply([_call("write_file", path="calc.py", content=NEW_CALC),
                           _call("write_file", path="tests/test_calc.py", content=NEW_TEST)])
        if "run_tests" not in names:
            return _reply([_call("run_tests")])
        status = next((d["response"]["result"].get("status") for d in done if d["name"] == "run_tests"), "unknown")
        return _reply([_call("finish_implementation", summary="Added subtract() to calc.py with a test.",
                             notes=f"sandbox run reported: {status}")])
    if "submit_review" in tools:
        return _reply([_call("submit_review", verdict="looks_good", summary="Small change with a test.", issues=[])])
    # chat: read the file, then answer from what the tool actually returned
    read = next((d["response"]["result"] for d in done if d["name"] == "read_file"), None)
    if read is None:
        return _reply([_call("read_file", path="calc.py")])
    return _reply([{"text": f"calc.py has {read.get('total_lines')} lines in this checkout."}])


def handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=respond(json.loads(request.content or b"{}")))


gemini.HTTPX_CLIENT = httpx.Client(transport=httpx.MockTransport(handler))

if __name__ == "__main__":
    import uvicorn

    from app.main import app

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"TEST-ONLY DEVFACTORY server with simulated Gemini on http://127.0.0.1:{port} (data {data})", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
