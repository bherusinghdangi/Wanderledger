import logging
import os
import random
import re
import time
from typing import Any, List, Optional
from google import genai
from google.genai import types
from google.genai.errors import APIError
from ..config import Config

logger = logging.getLogger("travel_planner.llm")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [travel_planner.llm] %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def _get_client(api_key: Optional[str] = None) -> genai.Client:
    key = api_key or os.getenv("GEMINI_API_KEY") or getattr(Config, "GEMINI_API_KEY", "")
    timeout_seconds = float(os.getenv("AGENT_TIMEOUT_SECONDS") or getattr(Config, "AGENT_TIMEOUT_SECONDS", 120))
    # google-genai HttpOptions timeout is configured in milliseconds
    http_opts = types.HttpOptions(timeout=int(timeout_seconds * 1000))
    return genai.Client(api_key=key or "missing-key", http_options=http_opts)


def _extract_retry_delay(exc: Exception) -> Optional[float]:
    """Extracts reported retry delay in seconds if present in error message or headers."""
    resp = getattr(exc, "response", None)
    if resp is not None:
        headers = getattr(resp, "headers", {})
        if "retry-after" in headers:
            try:
                return float(headers["retry-after"])
            except Exception:
                pass
    err_str = str(exc)
    m = re.search(r"retryDelay['\":\s]+(\d+(?:\.\d+)?)s?", err_str, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except Exception:
            pass
    m = re.search(r"retry in (\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except Exception:
            pass
    return None


def _get_status_code(exc: Exception) -> Optional[int]:
    """Safely extracts HTTP status code from exception."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    err_str = str(exc)
    if "429" in err_str:
        return 429
    if "400" in err_str:
        return 400
    if "500" in err_str or "503" in err_str or "502" in err_str:
        return 500
    return None


def generate_content(
    contents: List[types.Content],
    model: Optional[str] = None,
    tools: Optional[List[types.Tool]] = None,
    system_instruction: Optional[str] = None,
    max_output_tokens: Optional[int] = None,
    client: Optional[genai.Client] = None,
) -> types.GenerateContentResponse:
    """Invokes Gemini generate_content using the official google-genai SDK.
    - 429 and 5xx get exponential backoff with jitter (3 tries), honoring any retry delay.
    - 400 errors are not retried and are logged in full.
    - Output length configured from max_output_tokens or LLM_MAX_OUTPUT_TOKENS (default 8192).
    - Logs prompt tokens, output tokens, and the model for every LLM call.
    """
    model_name = (
        model
        or os.getenv("LLM_MODEL")
        or getattr(Config, "LLM_MODEL", "")
    )
    if not model_name:
        raise ValueError("No Gemini model specified. Set LLM_MODEL in environment or pass model.")

    if client is None:
        client = _get_client()

    limit = (
        max_output_tokens
        if max_output_tokens is not None
        else getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 8192)
    )

    config_kwargs: dict[str, Any] = {
        "max_output_tokens": limit,
    }
    if system_instruction:
        config_kwargs["system_instruction"] = system_instruction
    if tools:
        config_kwargs["tools"] = tools

    config = types.GenerateContentConfig(**config_kwargs)

    max_tries = 3
    for attempt in range(max_tries):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )

            # Log tokens and model
            prompt_tokens = 0
            output_tokens = 0
            if response.usage_metadata:
                prompt_tokens = response.usage_metadata.prompt_token_count or 0
                output_tokens = response.usage_metadata.candidates_token_count or 0

            logger.info(
                "Gemini LLM Call | Model: %s | Prompt Tokens: %d | Output Tokens: %d",
                model_name,
                prompt_tokens,
                output_tokens,
            )
            return response

        except Exception as exc:
            code = _get_status_code(exc)

            # 400 errors are NOT retried and are logged in full
            if code == 400:
                logger.error(
                    "Gemini 400 Client Error on model %s (not retried): %s",
                    model_name,
                    exc,
                    exc_info=True,
                )
                raise exc

            # 429 and 5xx are retried with exponential backoff and jitter
            if code == 429 or (code is not None and code >= 500) or isinstance(exc, APIError):
                if attempt < max_tries - 1:
                    delay = _extract_retry_delay(exc)
                    if delay is not None and 0 < delay <= 30:
                        sleep_time = delay + random.uniform(0.1, 0.5)
                    else:
                        sleep_time = (2 ** attempt) * 0.5 + random.uniform(0.1, 0.5)

                    logger.warning(
                        "Gemini %s on model %s (attempt %d/%d). Retrying in %.2fs. Error: %s",
                        code,
                        model_name,
                        attempt + 1,
                        max_tries,
                        sleep_time,
                        exc,
                    )
                    time.sleep(sleep_time)
                    continue
                else:
                    logger.error(
                        "Gemini retries exhausted for model %s after %d attempts. Error: %s",
                        model_name,
                        max_tries,
                        exc,
                    )
                    raise exc

            # Any other exception: log and raise
            logger.error("Gemini unexpected error on model %s: %s", model_name, exc, exc_info=True)
            raise exc


# Alias for backward compatibility if needed
chat = generate_content
