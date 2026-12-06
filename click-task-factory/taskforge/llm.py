"""Optional LLM adapter for feature discovery.

Configured only through environment variables on the server; nothing is
called unless a key is present, and keys are never returned by any function
here. Supported providers:

* ``anthropic`` - ``ANTHROPIC_API_KEY``, model ``TASKFORGE_LLM_MODEL`` (default claude-sonnet-5-5)
* ``groq``      - ``GROQ_API_KEY``, model default ``openai/gpt-oss-120b``
  (the model that produced the stored discovery batches)

Responses must be a JSON object ``{"candidates": [...]}``; they go through the
same deterministic validation as every other candidate.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "groq": "openai/gpt-oss-120b"}


class LLMNotConfigured(RuntimeError):
    pass


KEY_ENV = {"groq": "GROQ_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}


def _key(provider: str) -> str | None:
    value = os.environ.get(KEY_ENV[provider], "").strip()
    return value or None


def configured_provider() -> str | None:
    """Provider used for live discovery.

    ``TASKFORGE_LLM_PROVIDER`` selects one explicitly (``none`` disables live
    calls). Without it, Groq is used when ``GROQ_API_KEY`` is set (the
    project's existing integration), otherwise Anthropic when its key is set.
    """
    provider = os.environ.get("TASKFORGE_LLM_PROVIDER", "").strip().lower()
    if provider == "none":
        return None
    if provider in KEY_ENV:
        return provider if _key(provider) else None
    for candidate in ("groq", "anthropic"):
        if _key(candidate):
            return candidate
    return None


def model_for(provider: str) -> str:
    return os.environ.get("TASKFORGE_LLM_MODEL") or DEFAULT_MODELS[provider]


def provider_status() -> dict:
    """What the server knows about each provider. Never includes key material."""
    requested = os.environ.get("TASKFORGE_LLM_PROVIDER", "").strip().lower() or None
    active = configured_provider()
    return {
        "requested": requested,
        "active": active,
        "live_discovery_available": active is not None,
        "providers": [
            {
                "name": name,
                "key_env": env,
                "key_present": _key(name) is not None,
                "model": model_for(name),
                "active": name == active,
            }
            for name, env in KEY_ENV.items()
        ],
    }


def _redact(text: str, extra: str | None = None) -> str:
    for key in [_key(name) for name in KEY_ENV] + [extra]:
        if key:
            text = text.replace(key, "[redacted]")
    return text


def check_provider(provider: str, timeout: int = 30, api_key: str | None = None, model: str | None = None) -> dict:
    """Make one real, minimal request. Reports exactly what happened.

    ``api_key``/``model`` test a workspace-stored credential instead of the
    server's environment key; the key is redacted from every message."""
    if provider not in KEY_ENV:
        raise ValueError(f"unknown provider {provider!r}")
    model = model or model_for(provider)
    result = {"provider": provider, "model": model, "ok": False}
    if (api_key or _key(provider)) is None:
        result["error"] = f"{KEY_ENV[provider]} is not set on the server"
        result["error_kind"] = "missing_credentials"
        return result
    prompt = 'Reply with the JSON object {"ok": true} and nothing else.'
    t0 = time.time()
    try:
        text = _complete_text(provider, model, prompt, timeout=timeout, max_tokens=256, api_key=api_key)
        result["ok"] = True
        result["reply_excerpt"] = _redact(text.strip(), api_key)[:120]
    except urllib.error.HTTPError as exc:
        body = _redact(exc.read().decode("utf-8", "replace"), api_key)[:400]
        result["http_status"] = exc.code
        result["error_kind"] = "invalid_credentials" if exc.code in (401, 403) else "http_error"
        result["error"] = f"HTTP {exc.code}: {body}"
    except Exception as exc:  # network, timeout, malformed response
        result["error_kind"] = "connection_error"
        result["error"] = _redact(f"{type(exc).__name__}: {exc}", api_key)[:400]
    result["latency_ms"] = round((time.time() - t0) * 1000)
    return result


def _post(url: str, headers: dict, payload: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"content-type": "application/json", **headers}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https URLs)
        return json.loads(resp.read())


def _complete_text(provider: str, model: str, prompt: str, timeout: int = 120, max_tokens: int = 8000,
                   json_mode: bool = False, api_key: str | None = None, system: str | None = None) -> str:
    key = api_key or _key(provider)
    if key is None:
        raise LLMNotConfigured(f"{KEY_ENV[provider]} is not set")
    if provider == "anthropic":
        data = _post(
            ENDPOINTS[provider],
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
            {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}],
             **({"system": system} if system else {})},
            timeout,
        )
        return "".join(b.get("text", "") for b in data.get("content", []))
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {"model": model, "messages": messages, "max_completion_tokens": max_tokens}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    data = _post(ENDPOINTS[provider], {"authorization": f"Bearer {key}"}, payload, timeout)
    return data["choices"][0]["message"]["content"] or ""


def complete_json(prompt: str) -> tuple[dict, dict]:
    provider = configured_provider()
    if provider is None:
        raise LLMNotConfigured(
            "Set GROQ_API_KEY (or TASKFORGE_LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY) to enable live discovery."
        )
    model = model_for(provider)
    text = _complete_text(provider, model, prompt, json_mode=True)
    return extract_json(text), {"provider": provider, "model": model}


def extract_json(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end < start:
        raise ValueError("LLM response contains no JSON object")
    data = json.loads(cleaned[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM response JSON must be an object")
    return data
