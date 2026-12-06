"""TEST-ONLY server for the AI Engineer browser test (tests_frontend/ai_engineer_ui.js).

Starts the real DEVFACTORY app (in-process worker, throw-away SQLite database and data directory)
with the Gemini SDK's HTTP client replaced by a simulated Gemini endpoint. The real google-genai SDK
still builds and parses every request; only the network hop to Google is replaced, by a responder
that chooses a function call from the tools each request declares. Everything else is real: git,
indexing, tool execution, the Docker test sandbox, approvals.

Never use this to serve real users: it refuses to start when TASKFORGE_ENV=production.
Usage: python tests_frontend/ai_engineer_server.py [port]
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


def respond(body: dict) -> dict:
    tools = [d["name"] for t in body.get("tools", []) for d in t.get("functionDeclarations", [])]
    done = [p["functionResponse"] for c in body.get("contents", []) for p in c.get("parts", []) if "functionResponse" in p]
    names = [d["name"] for d in done]
    if not tools:
        return _reply([{"text": "ok"}])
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
