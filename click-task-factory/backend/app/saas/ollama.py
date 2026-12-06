"""Ollama provider access through HTTP API.

* The API endpoint comes from OLLAMA_API_URL (default: http://localhost:11434).
* The model is configured per workspace or via OLLAMA_MODEL environment variable.
* No API key is required for local Ollama instances (authentication is optional).
* Errors are classified so the UI can say what happened (unavailable, timeout, model not found, ...).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import traceback
from dataclasses import dataclass

import httpx

LOGGER = logging.getLogger("devfactory.ollama")

PROVIDER = "ollama"
DEFAULT_MODEL = "llama3.2"
DEFAULT_URL = "http://localhost:11434"
DEFAULT_ALLOWED_MODELS = ("llama3.2", "llama3.1", "llama3", "mistral", "codellama", "deepseek-coder", "qwen2.5-coder")

_lock = threading.Lock()
_last_call = 0.0


class OllamaError(RuntimeError):
    def __init__(self, kind: str, message: str, *, http_status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.http_status = http_status

    def payload(self) -> dict:
        return {"error_kind": self.kind, "error": str(self), "http_status": self.http_status}


@dataclass
class OllamaConfig:
    api_url: str
    model: str
    source: str  # "workspace" | "server"


def allowed_models() -> list[str]:
    raw = os.environ.get("OLLAMA_ALLOWED_MODELS", "").strip()
    return [m.strip() for m in raw.split(",") if m.strip()] if raw else list(DEFAULT_ALLOWED_MODELS)


def default_model() -> str:
    return (os.environ.get("OLLAMA_MODEL") or DEFAULT_MODEL).strip()


def server_url() -> str:
    return (os.environ.get("OLLAMA_API_URL") or DEFAULT_URL).strip().rstrip("/")


def check_model(model: str) -> str:
    model = (model or "").strip() or default_model()
    if model not in allowed_models():
        raise OllamaError("model_not_allowed",
                         f"model {model!r} is not on the allowed list ({', '.join(allowed_models())}); "
                         "set OLLAMA_ALLOWED_MODELS on the server to change it")
    return model


def redact(text: str, api_key: str | None = None) -> str:
    text = str(text)
    if api_key:
        text = text.replace(api_key, "[redacted]")
    return text


class Session:
    """One Ollama HTTP client session.

    The session keeps an httpx client for its lifetime and closes it on close().
    """

    def __init__(self, api_url: str, timeout_s: float = 120.0):
        self._api_url = api_url
        self._client = httpx.Client(timeout=timeout_s)
        self._closed = False
        self._state_lock = threading.Lock()

    @property
    def closed(self) -> bool:
        return self._closed

    def generate(self, model: str, messages: list[dict], config: dict) -> dict:
        """One chat completion call; raises OllamaError."""
        if self._closed:
            raise OllamaError("client_closed",
                             "the Ollama client of this session is already closed (the server may be "
                             "shutting down); the request was not sent")
        _throttle()
        try:
            payload = {
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": config.get("temperature", 0.2),
                    "num_predict": config.get("max_output_tokens", 8192),
                }
            }
            response = self._client.post(f"{self._api_url}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()
            if not data.get("message"):
                raise OllamaError("empty_response", "Ollama returned no message")
            return data
        except Exception as exc:
            raise _failed(exc, self._closed) from None

    def close(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._client.close()
        except Exception as exc:
            LOGGER.warning("closing an Ollama client failed: %s", type(exc).__name__)

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _throttle() -> None:
    global _last_call
    gap = float(os.environ.get("OLLAMA_MIN_INTERVAL_S", "0.5"))
    with _lock:
        wait = _last_call + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def usage(response: dict) -> dict:
    eval_count = response.get("eval_count", 0)
    prompt_count = response.get("prompt_eval_count", 0)
    return {"input_tokens": prompt_count, "output_tokens": eval_count}


def classify(exc: Exception, closed: bool = False) -> OllamaError:
    """Turn any exception into an OllamaError with a stable kind."""
    if isinstance(exc, OllamaError):
        return exc
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        message = str(exc)[:400]
        if status == 404:
            return OllamaError("model_not_found", f"Model not found: {message}", http_status=status)
        if status in (401, 403):
            return OllamaError("invalid_credentials", f"Authentication failed: {message}", http_status=status)
        if status >= 500:
            return OllamaError("server_error", f"Ollama server error: {message}", http_status=status)
        return OllamaError("http_error", f"HTTP {status}: {message}", http_status=status)
    if isinstance(exc, httpx.TimeoutException):
        return OllamaError("timeout", "Ollama did not answer before the timeout")
    if isinstance(exc, httpx.ConnectError):
        return OllamaError("connection_error",
                         f"Cannot connect to Ollama at {server_url()}. Is Ollama running?")
    if isinstance(exc, httpx.ConnectTimeout):
        return OllamaError("connection_error",
                         f"Connection timeout to Ollama at {server_url()}")
    return OllamaError("unexpected_error", f"{type(exc).__name__}: {str(exc)[:300]}")


_DIAGNOSE = {"unexpected_error", "connection_error", "timeout", "server_error", "client_closed"}


def _failed(exc: Exception, closed: bool = False) -> OllamaError:
    """Classify a failed request and log it."""
    err = classify(exc, closed)
    if closed and err.kind in ("unexpected_error", "connection_error"):
        err = OllamaError("client_closed",
                         "the request was interrupted because its Ollama client was closed "
                         "(the server is shutting down)")
    if err.kind in _DIAGNOSE:
        tb = redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        LOGGER.error("Ollama request failed: kind=%s exception=%s\n%s", err.kind, type(exc).__name__, tb)
    else:
        LOGGER.warning("Ollama request failed: kind=%s exception=%s http_status=%s",
                      err.kind, type(exc).__name__, err.http_status)
    return err


def check(api_url: str | None, model: str, timeout_s: float = 30.0) -> dict:
    """The connection test: one minimal real request. Reports exactly what happened."""
    result = {"provider": PROVIDER, "model": model, "ok": False}
    api_url = api_url or server_url()
    t0 = time.time()
    try:
        model = check_model(model)
        with Session(api_url, timeout_s) as session:
            messages = [{"role": "user", "content": "Reply with the single word: ok"}]
            response = session.generate(model, messages, {"temperature": 0, "max_output_tokens": 16})
        result["ok"] = True
        result["reply_excerpt"] = redact(response.get("message", {}).get("content", "")[:40])
    except OllamaError as exc:
        result.update(exc.payload())
    except Exception as exc:
        result.update(_failed(exc, False).payload())
    result["latency_ms"] = round((time.time() - t0) * 1000)
    return result


def list_models(api_url: str | None = None, timeout_s: float = 10.0) -> dict:
    """List available models from the Ollama server."""
    api_url = api_url or server_url()
    result = {"provider": PROVIDER, "ok": False, "models": []}
    try:
        with httpx.Client(timeout=timeout_s) as client:
            response = client.get(f"{api_url}/api/tags")
            response.raise_for_status()
            data = response.json()
            models = [m.get("name", "") for m in data.get("models", [])]
            result["ok"] = True
            result["models"] = models
    except Exception as exc:
        err = classify(exc)
        result.update(err.payload())
    return result
