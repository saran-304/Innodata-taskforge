"""Optional LLM adapter for feature discovery.

Configured only through environment variables; nothing is called unless a
provider and its key are present. Supported providers:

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
import urllib.request

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "groq": "openai/gpt-oss-120b"}


class LLMNotConfigured(RuntimeError):
    pass


def configured_provider() -> str | None:
    provider = os.environ.get("TASKFORGE_LLM_PROVIDER", "").strip().lower()
    if provider == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
        return provider
    if provider == "groq" and os.environ.get("GROQ_API_KEY"):
        return provider
    return None


def _post(url: str, headers: dict, payload: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"content-type": "application/json", **headers}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https URLs)
        return json.loads(resp.read())


def complete_json(prompt: str) -> tuple[dict, dict]:
    provider = configured_provider()
    if provider is None:
        raise LLMNotConfigured(
            "Set TASKFORGE_LLM_PROVIDER=anthropic|groq and the matching API key to enable live discovery."
        )
    model = os.environ.get("TASKFORGE_LLM_MODEL", DEFAULT_MODELS[provider])
    if provider == "anthropic":
        data = _post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            {"model": model, "max_tokens": 8000, "messages": [{"role": "user", "content": prompt}]},
        )
        text = "".join(b.get("text", "") for b in data.get("content", []))
    else:
        data = _post(
            "https://api.groq.com/openai/v1/chat/completions",
            {"authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
            },
        )
        text = data["choices"][0]["message"]["content"]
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
