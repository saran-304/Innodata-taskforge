"""Test double for the Gemini Developer API (tests only, never imported by the application).

A real HTTP server on 127.0.0.1 that speaks the Gemini REST shape. The application reaches it through the
real ``google-genai`` SDK exactly as it reaches Google: the SDK creates and owns its HTTP client (the same
client class and connection pool as in production), sends genuine requests over a socket and parses genuine
responses; only the address differs (``GOOGLE_GEMINI_BASE_URL``, which the SDK itself reads). Nothing is
injected into the SDK, so client lifecycle bugs (a client closed before or while it is used) show up here as
they would against Google.

Responses are scripted per test: text, function calls, Google-shaped errors, a hanging answer (``Hang``, for
timeouts) or a dropped connection (``DROP``).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def text(t: str, tokens: tuple[int, int] = (10, 2)) -> dict:
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1]}}


def call(name: str, **args) -> dict:
    return calls((name, args))


def calls(*items: tuple[str, dict]) -> dict:
    parts = [{"functionCall": {"name": n, "args": a}} for n, a in items]
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20}}


def error(code: int, status: str, message: str, details: list | None = None) -> tuple[int, dict]:
    return code, {"error": {"code": code, "message": message, "status": status, "details": details or []}}


QUOTA_DAILY = error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.", [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "17s"}])
BAD_KEY = error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.")


@dataclass(frozen=True)
class Hang:
    """Answer only after ``seconds`` (longer than the client's timeout: the client gives up first)."""
    seconds: float
    then: dict | None = None


DROP = object()  # close the connection without answering


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, like Google: connection reuse is visible in tests

    def do_POST(self):  # noqa: N802 - http.server naming
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {"_raw": raw.decode("utf-8", "replace")}
        request = {"url": f"{self.server.url}{self.path.lstrip('/')}", "path": self.path,
                   "headers": {k.lower(): v for k, v in self.headers.items()}, "json": body,
                   "client_port": self.client_address[1]}
        item = self.server.responder(request)
        if item is DROP:
            self.close_connection = True
            return
        if isinstance(item, Hang):
            time.sleep(item.seconds)
            item = item.then or text("late")
        status, payload = item if isinstance(item, tuple) else (200, item)
        data = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=UTF-8")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:  # the client gave up (timeout) or closed its pool
            self.close_connection = True

    def log_message(self, *args):  # quiet
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # a client that went away is not a test failure
        pass


class Endpoint:
    """A local Gemini-shaped HTTP endpoint; ``responder(request) -> item`` chooses each answer."""

    def __init__(self, responder: Callable[[dict], object]):
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.server.url = self.url
        self.server.responder = responder
        threading.Thread(target=self.server.serve_forever, name="fake-gemini", daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def use_endpoint(url: str, setenv: Callable[[str, str], None] | None = None) -> None:
    """Point the SDK at ``url`` and keep a configured HTTPS proxy from intercepting 127.0.0.1."""
    setenv = setenv or os.environ.__setitem__
    setenv("GOOGLE_GEMINI_BASE_URL", url)
    for name in ("NO_PROXY", "no_proxy"):
        hosts = [h for h in os.environ.get(name, "").split(",") if h]
        setenv(name, ",".join(hosts + [h for h in ("127.0.0.1", "localhost") if h not in hosts]))


_ENDPOINT: Endpoint | None = None
_endpoint_lock = threading.Lock()
CURRENT: FakeGemini | None = None  # the fake of the running test (set by install, restored by monkeypatch)


def _dispatch(request: dict):
    fake = CURRENT
    if fake is None:
        return 500, {"error": {"code": 500, "message": "fake: no test is using the endpoint", "status": "INTERNAL"}}
    return fake.answer(request)


def shared_endpoint() -> Endpoint:
    global _ENDPOINT
    with _endpoint_lock:
        if _ENDPOINT is None:
            _ENDPOINT = Endpoint(_dispatch)
        return _ENDPOINT


class FakeGemini:
    def __init__(self):
        self.script: list = []      # items: dict (200 body), (status, body), Hang, DROP, callable(request_json) -> item
        self.requests: list[dict] = []
        self.url = ""

    def push(self, *items) -> FakeGemini:
        self.script.extend(items)
        return self

    def answer(self, request: dict):
        self.requests.append(request)
        if not self.script:
            return 500, {"error": {"code": 500, "message": "fake: no scripted response", "status": "INTERNAL"}}
        item = self.script.pop(0)
        if callable(item):
            item = item(request["json"])
        return item

    def install(self, monkeypatch) -> FakeGemini:
        self.url = shared_endpoint().url
        monkeypatch.setattr(sys.modules[__name__], "CURRENT", self)
        use_endpoint(self.url, monkeypatch.setenv)
        monkeypatch.setenv("GEMINI_MIN_INTERVAL_S", "0")
        return self
