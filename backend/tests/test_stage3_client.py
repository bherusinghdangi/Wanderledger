from unittest.mock import MagicMock, patch
import pytest
from openai import RateLimitError, APIError
from app.llm.client import chat


def make_mock_completion(provider_name: str):
    mock_resp = MagicMock()
    mock_resp.id = f"chatcmpl-{provider_name}"
    mock_resp.choices = [
        MagicMock(message=MagicMock(content=f"Hello from {provider_name}", role="assistant"))
    ]
    mock_resp.usage = MagicMock(prompt_tokens=10, completion_tokens=20, total_tokens=30)
    return mock_resp


def test_primary_provider_success():
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = make_mock_completion("gemini-primary")

    with patch("app.llm.client._create_openai_client", return_value=mock_client):
        resp = chat(messages=[{"role": "user", "content": "Plan my trip"}])
        assert resp.id == "chatcmpl-gemini-primary"
        assert resp.usage.total_tokens == 30
        assert mock_client.chat.completions.create.call_count == 1


def test_client_fallback_on_429():
    # Primary returns 429 3 times -> backoff with jitter -> fallback succeeds
    primary_client = MagicMock()
    # Create realistic RateLimitError
    rle = RateLimitError(
        message="Rate limit exceeded",
        response=MagicMock(status_code=429, headers={}),
        body={"error": {"message": "Rate limit exceeded"}},
    )
    primary_client.chat.completions.create.side_effect = rle

    fallback_client = MagicMock()
    fallback_client.chat.completions.create.return_value = make_mock_completion("nvidia-fallback")

    def mock_create_client(api_key, base_url):
        if "generativelanguage" in base_url:
            return primary_client
        return fallback_client

    with patch("app.llm.client._create_openai_client", side_effect=mock_create_client), \
         patch("time.sleep", return_value=None) as mock_sleep:
        resp = chat(messages=[{"role": "user", "content": "Plan trip"}])

        # Primary was retried 3 times on 429
        assert primary_client.chat.completions.create.call_count == 3
        # Sleep was called for backoff with jitter
        assert mock_sleep.call_count == 2
        # Fallback was called once and succeeded
        assert fallback_client.chat.completions.create.call_count == 1
        assert resp.id == "chatcmpl-nvidia-fallback"
        assert resp.usage.total_tokens == 30


def test_client_fallback_on_provider_error():
    # Primary raises 500 APIError -> falls through to fallback
    primary_client = MagicMock()
    api_err = APIError(
        message="Internal server error",
        request=MagicMock(),
        body={"error": {"message": "Internal error"}},
    )
    primary_client.chat.completions.create.side_effect = api_err

    fallback_client = MagicMock()
    fallback_client.chat.completions.create.return_value = make_mock_completion("nvidia-fallback")

    def mock_create_client(api_key, base_url):
        if "generativelanguage" in base_url:
            return primary_client
        return fallback_client

    with patch("app.llm.client._create_openai_client", side_effect=mock_create_client):
        resp = chat(messages=[{"role": "user", "content": "Plan trip"}])

        assert primary_client.chat.completions.create.call_count == 1
        assert fallback_client.chat.completions.create.call_count == 1
        assert resp.id == "chatcmpl-nvidia-fallback"


def test_client_all_providers_fail_raises_runtime_error():
    primary_client = MagicMock()
    primary_client.chat.completions.create.side_effect = Exception("Primary down")

    fallback_client = MagicMock()
    fallback_client.chat.completions.create.side_effect = Exception("Fallback down")

    def mock_create_client(api_key, base_url):
        if "generativelanguage" in base_url:
            return primary_client
        return fallback_client

    with patch("app.llm.client._create_openai_client", side_effect=mock_create_client):
        with pytest.raises(RuntimeError, match="All LLM providers failed"):
            chat(messages=[{"role": "user", "content": "Plan trip"}])


def test_agent_timeout_seconds_env_used_for_client(monkeypatch):
    from app.llm.client import _create_openai_client

    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("AGENT_TIMEOUT_SECONDS", "42")

    with patch("app.llm.client.OpenAI") as mock_openai:
        _create_openai_client("test-key", "https://example.com/v1")
        mock_openai.assert_called_once_with(
            api_key="test-key",
            base_url="https://example.com/v1",
            timeout=42.0,
            max_retries=0,
        )
