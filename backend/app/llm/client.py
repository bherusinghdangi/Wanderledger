import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx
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


@dataclass
class LLMResponse:
    """Unified response object returned by any LLM in the chain."""
    provider: str
    model: str
    tool_name: Optional[str] = None
    tool_args: Optional[Dict[str, Any]] = None
    content: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    duration_seconds: float = 0.0
    finish_reason: Optional[str] = None
    raw_response: Any = None
    headers: Dict[str, str] = field(default_factory=dict)


class TokenGovernor:
    """Tracks token usage per (provider, model) in a sliding 60-second window.
    Reads x-ratelimit-* headers when present.
    Determines if a model has capacity before making an API call.
    """

    def __init__(self, window_seconds: float = 60.0):
        self.window_seconds = window_seconds
        # maps (provider, model) -> list of (timestamp, token_count)
        self._history: Dict[Tuple[str, str], List[Tuple[float, int]]] = {}
        # maps (provider, model) -> (timestamp, remaining_tokens)
        self._reported_remaining: Dict[Tuple[str, str], Tuple[float, int]] = {}
        # maps (provider, model) -> (timestamp, reset_seconds)
        self._reported_reset: Dict[Tuple[str, str], Tuple[float, float]] = {}

    def _prune(self, key: Tuple[str, str], now: float) -> None:
        if key in self._history:
            cutoff = now - self.window_seconds
            self._history[key] = [(t, count) for t, count in self._history[key] if t > cutoff]

    def record_usage(
        self,
        provider: str,
        model: str,
        total_tokens: int,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        key = (provider.lower(), model)
        now = time.time()
        self._prune(key, now)
        if key not in self._history:
            self._history[key] = []
        self._history[key].append((now, total_tokens))

        if headers:
            h_lower = {str(k).lower(): str(v) for k, v in headers.items()}
            rem = h_lower.get("x-ratelimit-remaining-tokens")
            if rem is not None:
                try:
                    self._reported_remaining[key] = (now, int(rem))
                except Exception:
                    pass
            reset_t = h_lower.get("x-ratelimit-reset-tokens")
            if reset_t:
                try:
                    sec = float(str(reset_t).rstrip("s"))
                    self._reported_reset[key] = (now, sec)
                except Exception:
                    pass

    def reset(self) -> None:
        """Clears usage history and rate limit data (useful for test resets)."""
        self._history.clear()
        self._reported_remaining.clear()
        self._reported_reset.clear()

    def get_used_in_window(self, provider: str, model: str) -> int:
        key = (provider.lower(), model)
        now = time.time()
        self._prune(key, now)
        return sum(count for _, count in self._history.get(key, []))

    def has_capacity(
        self,
        provider: str,
        model: str,
        estimated_input: int,
        max_output: int,
        limit: int,
    ) -> bool:
        """Checks if estimated_input + max_output + tokens_used_in_window <= 0.85 * limit."""
        key = (provider.lower(), model)
        now = time.time()
        self._prune(key, now)

        needed = estimated_input + max_output
        threshold = int(0.85 * limit)
        used = self.get_used_in_window(provider, model)

        logger.info(
            "Governor check %s:%s: needed=%d (in=%d, out=%d), reported_rem=%s, reported_reset=%s, used=%d, thresh=%d",
            provider,
            model,
            needed,
            estimated_input,
            max_output,
            self._reported_remaining.get(key),
            self._reported_reset.get(key),
            used,
            threshold,
        )

        if key in self._reported_remaining:
            rep_time, rep_rem = self._reported_remaining[key]
            if now - rep_time < 20.0:
                if needed <= rep_rem:
                    return True
                if key in self._reported_reset:
                    r_time, r_sec = self._reported_reset[key]
                    elapsed = now - r_time
                    remain_wait = r_sec - elapsed
                    if 0 < remain_wait <= 15.0:
                        logger.info("Token bucket refill needed (%.1fs <= 15s). Pausing before next call...", remain_wait)
                        time.sleep(remain_wait + 0.5)
                        return True
                return False

        return (used + needed) <= threshold

    can_call = has_capacity


# Global token governor instance
governor = TokenGovernor()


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
    resp = getattr(exc, "response", None)
    if resp is not None and hasattr(resp, "status_code"):
        return resp.status_code
    err_str = str(exc)
    if "413" in err_str:
        return 413
    if "429" in err_str:
        return 429
    if "404" in err_str:
        return 404
    if "400" in err_str:
        return 400
    if "500" in err_str or "503" in err_str or "502" in err_str:
        return 500
    return None


def _parse_groq_chain_entry(entry: str) -> Tuple[str, str]:
    """Parses 'provider:model' into (provider, model)."""
    parts = entry.strip().split(":", 1)
    if len(parts) == 2:
        return parts[0].strip().lower(), parts[1].strip()
    return "groq", parts[0].strip()


def call_groq_single(
    model: str,
    messages: List[Dict[str, str]],
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_output_tokens: Optional[int] = None,
    api_key: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
) -> LLMResponse:
    """Executes a single synchronous call against the Groq Chat Completions API via httpx."""
    key = api_key or os.getenv("GROQ_API_KEY") or getattr(Config, "GROQ_API_KEY", "")
    if not key:
        raise ValueError("Missing GROQ_API_KEY in environment or config.")

    limit = max_output_tokens or getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 2500)
    timeout = timeout_seconds or getattr(Config, "AGENT_TIMEOUT_SECONDS", 120.0)

    # Note: qwen/qwen3.8-27b on Groq has an OTPM (output tokens per minute) limit of 1000 on free tier
    if "qwen" in model.lower() and limit > 1000:
        limit = 1000

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": limit,
    }

    if "gpt-oss" in model.lower():
        payload["reasoning_effort"] = "low"

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = {"type": "function", "function": {"name": "submit_itinerary"}}

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    start_time = time.time()
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            json=payload,
            headers=headers,
        )

    latency = time.time() - start_time
    resp_headers = dict(resp.headers)

    if resp.status_code != 200:
        err_msg = resp.text
        try:
            err_json = resp.json()
            err_msg = err_json.get("error", {}).get("message", err_msg)
        except Exception:
            pass
        exc = Exception(f"Groq API error HTTP {resp.status_code}: {err_msg}")
        setattr(exc, "status_code", resp.status_code)
        setattr(exc, "response", resp)
        raise exc

    data = resp.json()
    usage = data.get("usage", {})
    prompt_tokens = usage.get("prompt_tokens", 0)
    completion_tokens = usage.get("completion_tokens", 0)
    total_tokens = usage.get("total_tokens", prompt_tokens + completion_tokens)

    governor.record_usage("groq", model, total_tokens, resp_headers)

    choice = data.get("choices", [{}])[0]
    finish_reason = choice.get("finish_reason")
    msg = choice.get("message", {})

    tool_name = None
    tool_args = None
    if msg.get("tool_calls"):
        tc = msg["tool_calls"][0]
        func = tc.get("function", {})
        tool_name = func.get("name")
        raw_args = func.get("arguments", "{}")
        if isinstance(raw_args, str):
            try:
                tool_args = json.loads(raw_args)
            except Exception as json_err:
                exc = ValueError(f"Failed to parse tool call arguments as JSON: {json_err}")
                setattr(exc, "raw_arguments", raw_args)
                raise exc
        elif isinstance(raw_args, dict):
            tool_args = raw_args

    return LLMResponse(
        provider="groq",
        model=model,
        tool_name=tool_name,
        tool_args=tool_args,
        content=msg.get("content"),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        duration_seconds=latency,
        finish_reason=finish_reason,
        raw_response=data,
        headers=resp_headers,
    )


def call_gemini_single(
    model: str,
    system_instruction: str,
    prompt: str,
    tools: Optional[List[types.Tool]] = None,
    max_output_tokens: Optional[int] = None,
    api_key: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
) -> LLMResponse:
    """Executes a single synchronous stateless call against Google Gemini via google-genai SDK."""
    key = api_key or os.getenv("GEMINI_API_KEY") or getattr(Config, "GEMINI_API_KEY", "")
    if not key:
        raise ValueError("Missing GEMINI_API_KEY in environment or config.")

    limit = max_output_tokens or getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 2500)
    timeout = timeout_seconds or getattr(Config, "AGENT_TIMEOUT_SECONDS", 120.0)

    http_opts = types.HttpOptions(timeout=int(timeout * 1000))
    client = genai.Client(api_key=key, http_options=http_opts)

    config_kwargs: Dict[str, Any] = {
        "max_output_tokens": limit,
        "system_instruction": system_instruction,
    }
    if tools:
        config_kwargs["tools"] = tools
        config_kwargs["tool_config"] = types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(
                mode="ANY",
                allowed_function_names=["submit_itinerary"],
            )
        )

    contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]

    start_time = time.time()
    resp = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(**config_kwargs),
    )
    latency = time.time() - start_time

    prompt_tokens = 0
    completion_tokens = 0
    if resp.usage_metadata:
        prompt_tokens = resp.usage_metadata.prompt_token_count or 0
        completion_tokens = resp.usage_metadata.candidates_token_count or 0
    total_tokens = prompt_tokens + completion_tokens

    governor.record_usage("gemini", model, total_tokens)

    candidate = resp.candidates[0] if resp.candidates else None
    finish_reason = getattr(candidate, "finish_reason", None)
    if hasattr(finish_reason, "name"):
        finish_reason = finish_reason.name

    tool_name = None
    tool_args = None
    content_text = None

    if candidate and candidate.content and candidate.content.parts:
        for part in candidate.content.parts:
            if getattr(part, "function_call", None):
                tool_name = part.function_call.name
                tool_args = part.function_call.args
                if isinstance(tool_args, str):
                    try:
                        tool_args = json.loads(tool_args)
                    except Exception:
                        pass
                elif not isinstance(tool_args, dict):
                    tool_args = dict(tool_args) if tool_args else {}
            elif getattr(part, "text", None):
                content_text = part.text

    return LLMResponse(
        provider="gemini",
        model=model,
        tool_name=tool_name,
        tool_args=tool_args,
        content=content_text,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        duration_seconds=latency,
        finish_reason=str(finish_reason),
        raw_response=resp,
    )


def execute_chain_call(
    system_instruction: str,
    prompt: str,
    gemini_tools: Optional[List[types.Tool]] = None,
    groq_tools: Optional[List[Dict[str, Any]]] = None,
    chain_override: Optional[str] = None,
    corrective_nudge: Optional[str] = None,
    max_output_override: Optional[int] = None,
) -> Tuple[LLMResponse, bool, List[Dict[str, Any]]]:
    """Executes a stateless LLM call using the prioritized LLM_CHAIN with TokenGovernor.
    Returns: (response, failover_occurred, call_records)
    """
    chain_raw = chain_override or getattr(Config, "LLM_CHAIN", "")
    if isinstance(chain_raw, list):
        entries = []
        for item in chain_raw:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                entries.append(f"{item[0]}:{item[1]}")
            else:
                entries.append(str(item))
    else:
        entries = [e.strip() for e in str(chain_raw).split(",") if e.strip()]
    if not entries:
        entries = ["gemini:gemini-3-flash-preview"]

    estimated_input = (len(system_instruction) + len(prompt)) // 4
    max_output = max_output_override or getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 2000)
    tpm_limit = getattr(Config, "GROQ_TPM_LIMIT", 8000)

    call_records: List[Dict[str, Any]] = []
    first_attempt = True
    failover_occurred = False

    for entry in entries:
        provider, model = _parse_groq_chain_entry(entry)
        if provider == "gemini" and (not model or model in ("<gemini model>", "gemini")):
            model = "gemini-3-flash-preview"

        # Check Token Governor capacity for Groq
        groq_max_out = min(max_output, 2500)
        if provider == "groq":
            if not governor.has_capacity("groq", model, estimated_input, groq_max_out, tpm_limit):
                logger.warning(
                    "Token governor: groq:%s sliding 60s usage exceeds 85%% of %d TPM. Skipping to next chain entry.",
                    model,
                    tpm_limit,
                )
                failover_occurred = True
                continue

        # Attempt call on this model
        if not first_attempt:
            failover_occurred = True
        first_attempt = False

        logger.info("Attempting LLM call on %s:%s (est_input=%d, max_out=%d)", provider, model, estimated_input, max_output)

        try:
            if provider == "groq":
                messages = [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": prompt},
                ]
                if corrective_nudge:
                    messages.append({"role": "user", "content": corrective_nudge})

                # Try with retry on 429 (<= 8s) and 5xx (up to 2 retries)
                response = None
                for attempt in range(3):
                    try:
                        response = call_groq_single(
                            model=model,
                            messages=messages,
                            tools=groq_tools,
                            max_output_tokens=groq_max_out,
                        )
                        break
                    except Exception as exc:
                        err_text = str(exc)
                        if ("parse tool call arguments as JSON" in err_text or "tool_use_failed" in err_text or "Tool choice is required" in err_text) and attempt == 0:
                            logger.warning("Groq %s tool arguments parse or tool choice failed. Retrying once with 'shorter'.", model)
                            retry_messages = list(messages)
                            retry_messages.append({"role": "user", "content": "You MUST call submit_itinerary with your complete plan. Keep all names under 40 chars, quotes under 80 chars."})
                            messages = retry_messages
                            continue
                        status = _get_status_code(exc)
                        if status == 413 or status == 404:
                            logger.warning("Groq %s returned %s. Failing over.", model, status)
                            raise exc
                        if status == 429:
                            delay = _extract_retry_delay(exc) or 2.0
                            if delay > 8.0 or attempt >= 1:
                                logger.warning("Groq %s 429 delay (%.1fs) exceeds 8s limit or retries exhausted. Failing over.", model, delay)
                                raise exc
                            logger.info("Groq %s 429 rate limit. Waiting %.1fs (attempt %d/2)...", model, delay, attempt + 1)
                            time.sleep(delay)
                            continue
                        if status and 500 <= status < 600 and attempt < 2:
                            backoff = (2 ** attempt) + random.uniform(0.1, 0.5)
                            logger.warning("Groq %s server error %d. Retrying in %.1fs...", model, status, backoff)
                            time.sleep(backoff)
                            continue
                        raise exc

                if response is None:
                    continue

                # Check if output was cut off or malformed JSON
                if response.finish_reason in ("length", "MAX_TOKENS") or response.tool_args is None:
                    logger.warning("Groq %s output cut off or missing tool args. Retrying once with 'shorter'.", model)
                    retry_messages = list(messages)
                    retry_messages.append({"role": "user", "content": "shorter: at most 4 items per day, names under 50 characters"})
                    try:
                        response = call_groq_single(
                            model=model,
                            messages=retry_messages,
                            tools=groq_tools,
                            max_output_tokens=groq_max_out,
                        )
                        if response.tool_args is None:
                            logger.warning("Groq %s tool args still missing after retry. Failing over.", model)
                            continue
                    except Exception as retry_err:
                        logger.warning("Corrective retry on %s failed: %s. Failing over.", model, retry_err)
                        continue

            elif provider == "gemini":
                # Gemini call with google-genai SDK
                response = None
                for attempt in range(3):
                    try:
                        response = call_gemini_single(
                            model=model,
                            system_instruction=system_instruction,
                            prompt=f"{prompt}\n\n{corrective_nudge}" if corrective_nudge else prompt,
                            tools=gemini_tools,
                            max_output_tokens=max_output,
                        )
                        break
                    except Exception as exc:
                        status = _get_status_code(exc)
                        if status == 413 or status == 404 or status == 400:
                            logger.warning("Gemini %s returned %s. Failing over.", model, status)
                            raise exc
                        if status == 429:
                            delay = _extract_retry_delay(exc) or 2.0
                            if delay > 8.0 or attempt >= 1:
                                logger.warning("Gemini %s 429 delay (%.1fs) exceeds 8s limit. Failing over.", model, delay)
                                raise exc
                            logger.info("Gemini %s 429 rate limit. Waiting %.1fs...", model, delay)
                            time.sleep(delay)
                            continue
                        if status and 500 <= status < 600 and attempt < 2:
                            backoff = (2 ** attempt) + random.uniform(0.1, 0.5)
                            logger.warning("Gemini %s server error %d. Retrying in %.1fs...", model, status, backoff)
                            time.sleep(backoff)
                            continue
                        raise exc

                if response is None:
                    continue

                if response.finish_reason in ("MAX_TOKENS", "length") or (gemini_tools and response.tool_args is None):
                    logger.warning("Gemini %s output cut off or missing tool args. Retrying once with 'shorter'.", model)
                    try:
                        response = call_gemini_single(
                            model=model,
                            system_instruction=system_instruction,
                            prompt=f"{prompt}\n\nPlease call submit_itinerary with your complete plan. Shorter: at most 3 items per day, names under 40 characters",
                            tools=gemini_tools,
                            max_output_tokens=max_output,
                        )
                    except Exception as retry_err:
                        logger.warning("Corrective retry on %s failed: %s. Failing over.", model, retry_err)
                        continue

            else:
                logger.warning("Unknown provider '%s'. Skipping entry.", provider)
                continue

            call_records.append({
                "model": f"{provider}:{model}",
                "tokens": response.total_tokens,
                "seconds": round(response.duration_seconds, 2),
            })
            return response, failover_occurred, call_records

        except Exception as exc:
            logger.warning("Model %s:%s failed: %s. Attempting failover to next chain entry.", provider, model, exc)
            failover_occurred = True
            continue

    raise RuntimeError("All models in LLM_CHAIN failed or exhausted token governor capacity.")


# Backward compatibility helpers for existing tests
def generate_content(contents: Any, model: Optional[str] = None, client: Optional[Any] = None, **kwargs) -> Any:
    """Synchronous generate_content wrapper with 429/5xx retry logic."""
    m = model or "gemini-3-flash-preview"
    c = client
    if c is None:
        key = kwargs.get("api_key") or os.getenv("GEMINI_API_KEY") or getattr(Config, "GEMINI_API_KEY", "")
        c = genai.Client(api_key=key)

    max_tries = 3
    base_backoff = 1.0
    # Filter out client from kwargs if passed
    call_kwargs = {k: v for k, v in kwargs.items() if k != "client"}

    for attempt in range(max_tries):
        try:
            return c.models.generate_content(model=m, contents=contents, **call_kwargs)
        except Exception as exc:
            status = _get_status_code(exc)
            if status == 400:
                logger.error("Gemini 400 error (not retrying): %s", exc)
                raise
            if status in (429, 500, 502, 503, 504) and attempt < max_tries - 1:
                reported_delay = _extract_retry_delay(exc)
                jitter = random.uniform(0.1, 0.5)
                delay = (reported_delay + jitter) if reported_delay is not None else (base_backoff * (2 ** attempt) + jitter)
                logger.warning("Gemini %s (attempt %d/%d). Sleeping %.2fs...", status, attempt + 1, max_tries, delay)
                time.sleep(delay)
                continue
            raise


def chat(messages: Any, tools: Optional[Any] = None, **kwargs) -> Any:
    """Compatibility wrapper for tests that call chat."""
    sys_inst = ""
    prompt = ""
    for m in messages or []:
        if isinstance(m, dict):
            if m.get("role") == "system":
                sys_inst = m.get("content", "")
            elif m.get("role") == "user":
                prompt += "\n" + m.get("content", "")
    resp, _, _ = execute_chain_call(
        system_instruction=sys_inst,
        prompt=prompt.strip(),
        groq_tools=tools if isinstance(tools, list) else None,
    )
    return resp
