"""Gemini Developer API access through the official Google Gen AI SDK (``google-genai``).

* The API key comes from the workspace's encrypted provider record, else the server's
  ``GEMINI_API_KEY``. It is passed only to the SDK client and redacted from every message.
* The model is exactly the configured one and must be on ``GEMINI_ALLOWED_MODELS``; there is
  no automatic fallback to another model.
* Errors are classified so the UI can say what happened (quota, rate limit, bad key, ...).
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass

import httpx

PROVIDER = "gemini"
DEFAULT_MODEL = "gemini-2.5-flash"
# Models Google offers on the Gemini API free tier (operators can change the list; Google decides
# eligibility and limits, and whether a key is billed depends on its Google Cloud project).
DEFAULT_ALLOWED = ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.0-flash-lite")

# Tests (and only tests) set this to an ``httpx.Client`` with a mock transport.
HTTPX_CLIENT: httpx.Client | None = None

_lock = threading.Lock()
_last_call = 0.0


class GeminiError(RuntimeError):
    def __init__(self, kind: str, message: str, *, http_status: int | None = None, retry_after_s: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status
        self.retry_after_s = retry_after_s

    def payload(self) -> dict:
        return {"error_kind": self.kind, "error": str(self), "http_status": self.http_status,
                "retry_after_s": self.retry_after_s}


@dataclass
class GeminiConfig:
    api_key: str
    model: str
    source: str  # "workspace" | "server"


def allowed_models() -> list[str]:
    raw = os.environ.get("GEMINI_ALLOWED_MODELS", "").strip()
    return [m.strip() for m in raw.split(",") if m.strip()] if raw else list(DEFAULT_ALLOWED)


def default_model() -> str:
    return (os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL).strip()


def server_key() -> str | None:
    return (os.environ.get("GEMINI_API_KEY") or "").strip() or None


def check_model(model: str) -> str:
    model = (model or "").strip() or default_model()
    if model not in allowed_models():
        raise GeminiError("model_not_allowed", f"model {model!r} is not on the allowed list ({', '.join(allowed_models())}); "
                                               "set GEMINI_ALLOWED_MODELS on the server to change it")
    return model


def redact(text: str, key: str | None) -> str:
    text = str(text)
    for k in (key, server_key()):
        if k:
            text = text.replace(k, "[redacted]")
    return re.sub(r"AIza[0-9A-Za-z_\-]{30,}", "[redacted]", text)


def client(api_key: str, timeout_s: float = 120.0):
    from google import genai
    from google.genai import types

    opts = types.HttpOptions(
        timeout=int(timeout_s * 1000),
        retry_options=types.HttpRetryOptions(attempts=3, http_status_codes=[500, 502, 503, 504]),
        **({"httpx_client": HTTPX_CLIENT} if HTTPX_CLIENT is not None else {}),
    )
    return genai.Client(api_key=api_key, http_options=opts)


def _retry_delay(details) -> float | None:
    for d in details or []:
        if isinstance(d, dict) and str(d.get("@type", "")).endswith("RetryInfo"):
            m = re.match(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    return None


def _quota_ids(details) -> list[str]:
    ids = []
    for d in details or []:
        if isinstance(d, dict) and str(d.get("@type", "")).endswith("QuotaFailure"):
            ids += [str(v.get("quotaId", "")) for v in d.get("violations", []) if isinstance(v, dict)]
    return ids


def classify(exc: Exception, key: str | None) -> GeminiError:
    """Turn any SDK/transport exception into a GeminiError with a stable kind."""
    from google.genai import errors

    if isinstance(exc, GeminiError):
        return exc
    if isinstance(exc, errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "")
        message = redact(getattr(exc, "message", "") or str(exc), key)[:400]
        details = getattr(exc, "details", None)
        if isinstance(details, dict):
            details = (details.get("error") or {}).get("details", [])
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            ids = _quota_ids(details)
            daily = any("PerDay" in i for i in ids)
            return GeminiError("quota_exhausted" if daily else "rate_limited",
                               ("Daily free-tier quota exhausted" if daily else "Rate limit reached") + f": {message}",
                               http_status=429, retry_after_s=_retry_delay(details))
        if code in (401, 403) or "API key not valid" in message or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return GeminiError("invalid_credentials", message, http_status=code)
        if code == 404:
            return GeminiError("model_not_found", message, http_status=code)
        if code and code >= 500:
            return GeminiError("server_error", message, http_status=code)
        return GeminiError("api_error", message, http_status=code)
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return GeminiError("timeout", "Gemini did not answer before the timeout")
    if isinstance(exc, httpx.HTTPError | OSError):
        return GeminiError("connection_error", redact(f"{type(exc).__name__}: {exc}", key)[:300])
    return GeminiError("unexpected_error", redact(f"{type(exc).__name__}: {exc}", key)[:300])


def _throttle() -> None:
    global _last_call
    gap = float(os.environ.get("GEMINI_MIN_INTERVAL_S", "6"))
    with _lock:
        wait = _last_call + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def generate(conf: GeminiConfig, contents, config, timeout_s: float = 120.0):
    """One ``generate_content`` call; raises GeminiError. Never retries 429 or changes the model."""
    _throttle()
    try:
        response = client(conf.api_key, timeout_s).models.generate_content(model=conf.model, contents=contents, config=config)
    except Exception as exc:  # classified, key redacted
        raise classify(exc, conf.api_key) from None
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        reason = getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
        raise GeminiError("blocked" if reason else "empty_response",
                          f"Gemini returned no candidate{f' (blocked: {reason})' if reason else ''}")
    return response


def usage(response) -> dict:
    u = getattr(response, "usage_metadata", None)
    return {"input_tokens": int(getattr(u, "prompt_token_count", 0) or 0),
            "output_tokens": int(getattr(u, "candidates_token_count", 0) or 0)}


def check(api_key: str | None, model: str, timeout_s: float = 30.0) -> dict:
    """The connection test: one minimal real request. Reports exactly what happened."""
    from google.genai import types

    result = {"provider": PROVIDER, "model": model, "ok": False}
    if not api_key:
        result.update(error_kind="missing_credentials", error="no Gemini API key: save one in Settings or set GEMINI_API_KEY on the server")
        return result
    t0 = time.time()
    try:
        model = check_model(model)
        response = generate(GeminiConfig(api_key, model, ""), "Reply with the single word: ok",
                            types.GenerateContentConfig(max_output_tokens=16, temperature=0), timeout_s)
        result["ok"] = True
        result["reply_excerpt"] = redact((response.text or "").strip(), api_key)[:40]
    except GeminiError as exc:
        result.update(exc.payload())
    result["latency_ms"] = round((time.time() - t0) * 1000)
    return result
