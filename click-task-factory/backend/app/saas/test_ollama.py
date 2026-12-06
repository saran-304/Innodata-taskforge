"""Tests for Ollama provider integration."""

import pytest
from unittest.mock import Mock, patch
from app.saas import ollama


def test_allowed_models():
    """Test that allowed models are configurable."""
    models = ollama.allowed_models()
    assert isinstance(models, list)
    assert len(models) > 0
    assert "llama3.2" in models


def test_default_model():
    """Test default model configuration."""
    model = ollama.default_model()
    assert isinstance(model, str)
    assert model in ollama.allowed_models()


def test_server_url():
    """Test server URL configuration."""
    url = ollama.server_url()
    assert isinstance(url, str)
    assert url.startswith("http://")


def test_check_model():
    """Test model validation."""
    model = ollama.check_model("llama3.2")
    assert model == "llama3.2"

    with pytest.raises(ollama.OllamaError) as exc:
        ollama.check_model("invalid-model")
    assert exc.value.kind == "model_not_allowed"


def test_redact():
    """Test key redaction."""
    text = "My key is sk-1234567890abcdef"
    redacted = ollama.redact(text, "sk-1234567890abcdef")
    assert "sk-1234567890abcdef" not in redacted
    assert "[redacted]" in redacted


def test_usage():
    """Test usage extraction from response."""
    response = {
        "eval_count": 100,
        "prompt_eval_count": 50,
    }
    usage = ollama.usage(response)
    assert usage["input_tokens"] == 50
    assert usage["output_tokens"] == 100


def test_classify_http_error():
    """Test HTTP error classification."""
    import httpx

    exc = httpx.HTTPStatusError("Not Found", request=Mock(), response=Mock(status_code=404))
    err = ollama.classify(exc)
    assert err.kind == "model_not_found"
    assert err.http_status == 404

    exc = httpx.HTTPStatusError("Server Error", request=Mock(), response=Mock(status_code=500))
    err = ollama.classify(exc)
    assert err.kind == "server_error"


def test_classify_connection_error():
    """Test connection error classification."""
    import httpx

    exc = httpx.ConnectError("Cannot connect")
    err = ollama.classify(exc)
    assert err.kind == "connection_error"

    exc = httpx.ConnectTimeout("Timeout")
    err = ollama.classify(exc)
    assert err.kind == "timeout"  # ConnectTimeout is classified as timeout


def test_classify_timeout():
    """Test timeout classification."""
    import httpx

    exc = httpx.TimeoutException("Timeout")
    err = ollama.classify(exc)
    assert err.kind == "timeout"


@patch("app.saas.ollama.Session")
def test_check_connection_success(mock_session):
    """Test successful connection check."""
    mock_response = Mock()
    mock_response.get.return_value = {"content": "ok"}
    mock_instance = Mock()
    mock_instance.generate.return_value = {"message": {"content": "ok"}}
    mock_session.return_value.__enter__.return_value = mock_instance

    result = ollama.check("http://localhost:11434", "llama3.2")
    assert result["ok"] is True
    assert result["provider"] == "ollama"


@patch("app.saas.ollama.Session")
def test_check_connection_failure(mock_session):
    """Test failed connection check."""
    mock_session.side_effect = ollama.OllamaError("connection_error", "Cannot connect")

    result = ollama.check("http://localhost:11434", "llama3.2")
    assert result["ok"] is False
    assert result["error_kind"] == "connection_error"


@patch("httpx.Client")
def test_list_models_success(mock_client):
    """Test successful model listing."""
    mock_response = Mock()
    mock_response.raise_for_status = Mock()
    mock_response.json.return_value = {"models": [{"name": "llama3.2"}, {"name": "mistral"}]}
    mock_instance = Mock()
    mock_instance.get.return_value = mock_response
    mock_client.return_value.__enter__.return_value = mock_instance

    result = ollama.list_models("http://localhost:11434")
    assert result["ok"] is True
    assert len(result["models"]) == 2
    assert "llama3.2" in result["models"]
