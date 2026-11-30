import os
from pathlib import Path
import re
from unittest.mock import MagicMock, patch
import pytest

from google.genai import types
from google.genai.errors import APIError
from app.llm.client import generate_content, chat, _extract_retry_delay, _get_status_code


def make_mock_response(model_name: str = "gemini-2.5-flash", prompt_tokens: int = 25, completion_tokens: int = 40):
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=f"Response from {model_name}")],
                ),
                finish_reason=types.FinishReason.STOP,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt_tokens,
            candidates_token_count=completion_tokens,
            total_token_count=prompt_tokens + completion_tokens,
        ),
    )


class MockAPIError(APIError):
    def __init__(self, message: str, code: int):
        self.code = code
        self.message = message
        super().__init__(code=code, response_json={"error": {"code": code, "message": message}})


def test_primary_gemini_success():
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = make_mock_response("gemini-2.5-flash")

    contents = [types.Content(role="user", parts=[types.Part.from_text(text="Plan trip")])]
    resp = generate_content(contents=contents, model="gemini-2.5-flash", client=mock_client)

    assert mock_client.models.generate_content.call_count == 1
    assert resp.usage_metadata.prompt_token_count == 25
    assert resp.usage_metadata.candidates_token_count == 40


def test_client_429_then_success():
    """Requirement: 429 gets exponential backoff with jitter (3 tries), then succeeds."""
    mock_client = MagicMock()
    err_429 = MockAPIError("Resource exhausted: Rate limit exceeded (retry in 1.5s)", code=429)
    success_resp = make_mock_response("gemini-2.5-flash")

    mock_client.models.generate_content.side_effect = [err_429, err_429, success_resp]

    contents = [types.Content(role="user", parts=[types.Part.from_text(text="Plan trip")])]
    with patch("time.sleep", return_value=None) as mock_sleep:
        resp = generate_content(contents=contents, model="gemini-2.5-flash", client=mock_client)

        assert mock_client.models.generate_content.call_count == 3
        assert mock_sleep.call_count == 2
        # Ensure sleep delay extracted the retry delay of 1.5s (+ jitter)
        first_sleep_arg = mock_sleep.call_args_list[0][0][0]
        assert first_sleep_arg >= 1.5
        assert resp.usage_metadata.prompt_token_count == 25


def test_client_400_not_retried():
    """Requirement: 400 errors are not retried and are logged in full."""
    mock_client = MagicMock()
    err_400 = MockAPIError("Invalid argument: Function call is missing thought_signature", code=400)
    mock_client.models.generate_content.side_effect = err_400

    contents = [types.Content(role="user", parts=[types.Part.from_text(text="Plan trip")])]
    with patch("time.sleep", return_value=None) as mock_sleep:
        with pytest.raises(APIError) as exc_info:
            generate_content(contents=contents, model="gemini-2.5-flash", client=mock_client)

        assert exc_info.value.code == 400
        # Exactly 1 call, zero sleeps
        assert mock_client.models.generate_content.call_count == 1
        assert mock_sleep.call_count == 0


def test_extract_retry_delay():
    exc = Exception("Rate limit: please retry in 5.2s")
    delay = _extract_retry_delay(exc)
    assert delay == 5.2

    exc2 = Exception("RateLimit: {'retryDelay': '3.0s'}")
    delay2 = _extract_retry_delay(exc2)
    assert delay2 == 3.0


def test_grep_no_groq_openai_nvidia_imports():
    """Requirement: a grep test that no Groq/OpenAI/NVIDIA import exists in app code."""
    app_dir = Path(__file__).resolve().parent.parent / "app"
    forbidden_pattern = re.compile(
        r"^\s*(?:import\s+(?:openai|groq|nvidia)|from\s+(?:openai|groq|nvidia))\b",
        re.IGNORECASE,
    )

    violations = []
    for py_file in app_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for line_num, line in enumerate(content.splitlines(), start=1):
            if forbidden_pattern.search(line):
                violations.append(f"{py_file.name}:{line_num}: {line.strip()}")

    assert not violations, f"Forbidden imports found in app code:\n" + "\n".join(violations)
