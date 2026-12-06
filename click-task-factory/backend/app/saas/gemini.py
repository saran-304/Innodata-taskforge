"""Gemini Developer API access through the official Google Gen AI SDK (``google-genai``).

* The API key comes from the workspace's encrypted provider record, else the server's
  ``GEMINI_API_KEY``. It is passed only to the SDK client and redacted from every message.
* The model is exactly the configured one and must be on ``GEMINI_ALLOWED_MODELS``; there is
  no automatic fallback to another model.
* Errors are classified so the UI can say what happened (quota, rate limit, bad key, ...).

Client lifecycle (see ``Session``): a ``genai.Client`` closes the HTTP connection pool it created as soon as
the ``Client`` object itself is garbage-collected (``Client.__del__``). Code must therefore keep the
``Client`` referenced for as long as it is used: never ``genai.Client(...).models.generate_content(...)``
on a temporary, which closes the pool before the request is sent ("Cannot send a request, as the client
has been closed"). Each ``Session`` owns one client, keeps it for its whole use (one connection test, or
every model call of one job) and closes it once; ``close_all()`` closes what is still open at shutdown.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import traceback
import weakref
from dataclasses import dataclass

import httpx

try:  # google-genai >= 3 sends requests through httpx2 (a fork of httpx with its own exception classes)
    import httpx2
except ImportError:  # pragma: no cover - older SDKs use httpx only
    httpx2 = None

LOGGER = logging.getLogger("devfactory.gemini")
_TIMEOUT_ERRORS = tuple(m.TimeoutException for m in (httpx, httpx2) if m is not None) + (TimeoutError,)
_TRANSPORT_ERRORS = tuple(m.HTTPError for m in (httpx, httpx2) if m is not None) + (OSError,)

PROVIDER = "gemini"
DEFAULT_MODEL = "gemini-2.5-flash"
# Models Google offers on the Gemini API free tier (operators can change the list; Google decides
# eligibility and limits, and whether a key is billed depends on its Google Cloud project).
DEFAULT_ALLOWED = ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-2.0-flash-lite")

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


def _new_client(api_key: str, timeout_s: float):
    """A new SDK client. The SDK creates (and owns) its HTTP connection pool: whoever holds the returned
    object must keep it referenced while using it and close it (``Session`` does both)."""
    from google import genai
    from google.genai import types

    opts = types.HttpOptions(
        timeout=int(timeout_s * 1000),
        retry_options=types.HttpRetryOptions(attempts=3, http_status_codes=[500, 502, 503, 504]),
    )
    return genai.Client(api_key=api_key, http_options=opts)


_open_sessions: weakref.WeakSet = weakref.WeakSet()
_open_lock = threading.Lock()


class Session:
    """One Gemini client with a clear owner and lifetime.

    The session keeps a strong reference to its ``genai.Client`` from creation to ``close()``, so the SDK's
    connection pool stays open for every request made through it (consecutive calls reuse one pool), and
    closes it exactly once. After ``close()`` a request is refused with ``GeminiError("client_closed")``;
    nothing is re-created behind the caller's back. Use it as a context manager, or call ``close()``.
    """

    def __init__(self, api_key: str, timeout_s: float = 120.0):
        self._key = api_key
        self._client = _new_client(api_key, timeout_s)
        self._closed = False
        self._state_lock = threading.Lock()
        with _open_lock:
            _open_sessions.add(self)

    @property
    def closed(self) -> bool:
        return self._closed

    def generate(self, model: str, contents, config):
        """One ``generate_content`` call; raises GeminiError. Never retries 429 or changes the model."""
        if self._closed:
            raise GeminiError("client_closed", "the Gemini client of this session is already closed (the server may be "
                                               "shutting down); the request was not sent")
        _throttle()
        try:
            response = self._client.models.generate_content(model=model, contents=contents, config=config)
        except Exception as exc:  # classified, logged without the key
            raise _failed(exc, self._key, model, closed=self._closed) from None
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            reason = getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
            raise GeminiError("blocked" if reason else "empty_response",
                              f"Gemini returned no candidate{f' (blocked: {reason})' if reason else ''}")
        return response

    def close(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
        try:
            close = getattr(self._client, "close", None)  # closes the SDK-owned connection pool
            if close is None:  # google-genai releases before Client.close(): close the HTTP client it created
                close = getattr(getattr(getattr(self._client, "_api_client", None), "_httpx_client", None), "close", None)
            if close is not None:
                close()
        except Exception as exc:  # noqa: BLE001 - closing must not mask the caller's own outcome
            LOGGER.warning("closing a Gemini client failed: %s", type(exc).__name__)
        with _open_lock:
            _open_sessions.discard(self)

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def open_sessions() -> int:
    with _open_lock:
        return sum(1 for s in _open_sessions if not s.closed)


def close_all() -> int:
    """Close every session still open (API and worker shutdown). Returns how many were closed."""
    with _open_lock:
        sessions = [s for s in _open_sessions if not s.closed]
    for s in sessions:
        s.close()
    if sessions:
        LOGGER.info("closed %d open Gemini client(s) at shutdown", len(sessions))
    return len(sessions)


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
    if isinstance(exc, _TIMEOUT_ERRORS):
        return GeminiError("timeout", "Gemini did not answer before the timeout")
    if isinstance(exc, _TRANSPORT_ERRORS):
        return GeminiError("connection_error", redact(f"{type(exc).__name__}: {exc}", key)[:300])
    return GeminiError("unexpected_error", redact(f"{type(exc).__name__}: {exc}", key)[:300])


# kinds that point at the server or its connection (logged with the traceback) rather than at Google's answer
_DIAGNOSE = {"unexpected_error", "connection_error", "timeout", "server_error", "client_closed"}


def _failed(exc: Exception, key: str | None, model: str, *, closed: bool = False) -> GeminiError:
    """Classify a failed request and log it for the operator. The log holds the exception type, the
    classification and (for server-side problems) the traceback, all passed through ``redact``; never the
    key, request headers or the prompt."""
    err = classify(exc, key)
    if closed and err.kind in ("unexpected_error", "connection_error"):
        err = GeminiError("client_closed", "the request was interrupted because its Gemini client was closed "
                                           "(the server is shutting down)")
    if err.kind in _DIAGNOSE:
        tb = redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), key)
        LOGGER.error("Gemini request failed: kind=%s exception=%s model=%s\n%s", err.kind, type(exc).__name__, model, tb)
    else:
        LOGGER.warning("Gemini request failed: kind=%s exception=%s model=%s http_status=%s",
                       err.kind, type(exc).__name__, model, err.http_status)
    return err


def _throttle() -> None:
    global _last_call
    gap = float(os.environ.get("GEMINI_MIN_INTERVAL_S", "6"))
    with _lock:
        wait = _last_call + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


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
        with Session(api_key, timeout_s) as session:  # one client, owned by this test, closed when it ends
            response = session.generate(model, "Reply with the single word: ok",
                                        types.GenerateContentConfig(max_output_tokens=16, temperature=0))
        result["ok"] = True
        result["reply_excerpt"] = redact((response.text or "").strip(), api_key)[:40]
    except GeminiError as exc:
        result.update(exc.payload())
    except Exception as exc:  # noqa: BLE001 - e.g. the SDK refusing its configuration: reported, never hidden
        result.update(_failed(exc, api_key, model).payload())
    result["latency_ms"] = round((time.time() - t0) * 1000)
    return result
