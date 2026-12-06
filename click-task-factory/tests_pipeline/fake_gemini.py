"""Test double for the Gemini Developer API (tests only, never imported by the application).

It plugs an ``httpx.MockTransport`` into the real ``google-genai`` SDK, so the SDK builds and
parses genuine REST requests/responses; only the network hop is simulated. Responses are
scripted per test: text, function calls, or Google-shaped errors.
"""

from __future__ import annotations

import json

import httpx

from app.saas import gemini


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


class FakeGemini:
    def __init__(self):
        self.script: list = []      # items: dict (200 body), (status, body), callable(request_json) -> dict, Exception
        self.requests: list[dict] = []

    def push(self, *items) -> FakeGemini:
        self.script.extend(items)
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.requests.append({"url": str(request.url), "headers": dict(request.headers), "json": body})
        if not self.script:
            return httpx.Response(500, json={"error": {"code": 500, "message": "fake: no scripted response", "status": "INTERNAL"}})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(body)
        if isinstance(item, tuple):
            return httpx.Response(item[0], json=item[1])
        return httpx.Response(200, json=item)

    def install(self, monkeypatch) -> FakeGemini:
        monkeypatch.setattr(gemini, "HTTPX_CLIENT", httpx.Client(transport=httpx.MockTransport(self.handler)))
        monkeypatch.setenv("GEMINI_MIN_INTERVAL_S", "0")
        return self
