import os
import random
import time
from typing import Any, Dict, List, Optional
from openai import OpenAI, RateLimitError, APIError
from ..config import Config


def _create_openai_client(api_key: str, base_url: str) -> OpenAI:
    """Instantiates a synchronous OpenAI client configured with the given base_url."""
    timeout = float(
        os.getenv("LLM_TIMEOUT_SECONDS")
        or os.getenv("AGENT_TIMEOUT_SECONDS")
        or getattr(Config, "AGENT_TIMEOUT_SECONDS", getattr(Config, "LLM_TIMEOUT_SECONDS", 120.0))
    )
    return OpenAI(
        api_key=api_key or "missing-key",
        base_url=base_url,
        timeout=timeout,
        max_retries=0,
    )


def chat(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    provider: Optional[str] = None,
) -> Any:
    """Sends chat completion request with primary provider (Gemini OpenAI-compatible)
    and fallback provider (Groq or NVIDIA NIM).
    If provider is specified ('gemini', 'groq', or 'nvidia'), forces that provider.
    On 429: exponential backoff with jitter (3 tries), then falls through to next provider.
    Returns the OpenAI-format response including usage.
    """
    fallback_provider = (
        os.getenv("FALLBACK_PROVIDER") or getattr(Config, "FALLBACK_PROVIDER", "nvidia")
    ).lower().strip()

    gemini_model = (
        os.getenv("GEMINI_MODEL")
        or os.getenv("LLM_MODEL")
        or getattr(Config, "GEMINI_MODEL", "gemini-3.8-flash")
    )
    nvidia_model = (
        os.getenv("NVIDIA_MODEL")
        or (os.getenv("FALLBACK_MODEL") if fallback_provider == "nvidia" else None)
        or getattr(Config, "NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
    )
    groq_model = (
        os.getenv("GROQ_MODEL")
        or (os.getenv("FALLBACK_MODEL") if fallback_provider == "groq" else None)
        or getattr(Config, "GROQ_MODEL", "llama-3.3-70b-versatile")
    )

    all_providers = [
        {
            "id": "gemini",
            "name": "Gemini (Primary)",
            "api_key": os.getenv("GEMINI_API_KEY", getattr(Config, "GEMINI_API_KEY", "")),
            "base_url": os.getenv("GEMINI_BASE_URL", getattr(Config, "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")),
            "model": gemini_model,
        },
        {
            "id": "groq",
            "name": "Groq (Fallback)",
            "api_key": os.getenv("GROQ_API_KEY", getattr(Config, "GROQ_API_KEY", "")),
            "base_url": os.getenv("GROQ_BASE_URL", getattr(Config, "GROQ_BASE_URL", "https://api.groq.com/openai/v1")),
            "model": groq_model,
        },
        {
            "id": "nvidia",
            "name": "NVIDIA NIM (Fallback)",
            "api_key": os.getenv("NVIDIA_API_KEY", getattr(Config, "NVIDIA_API_KEY", "")),
            "base_url": os.getenv("NVIDIA_BASE_URL", getattr(Config, "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")),
            "model": nvidia_model,
        },
    ]

    if provider:
        p_name = provider.lower().strip()
        matched = [p for p in all_providers if p_name in p["id"].lower() or p_name in p["name"].lower()]
        if not matched:
            raise ValueError(f"Unknown provider '{provider}'. Available: gemini, groq, nvidia")
        providers = matched
    else:
        primary = [p for p in all_providers if p["id"] == "gemini"]
        fallback = [p for p in all_providers if p["id"] == fallback_provider]
        if not fallback:
            fallback = [p for p in all_providers if p["id"] == "nvidia"]
        providers = primary + fallback

    last_errors = []

    for provider in providers:
        client = _create_openai_client(
            api_key=provider["api_key"],
            base_url=provider["base_url"],
        )

        candidate_models = [provider["model"]]
        if provider["id"] == "groq" and "llama-3.1-8b-instant" not in candidate_models:
            candidate_models.append("llama-3.1-8b-instant")

        for current_model in candidate_models:
            call_kwargs: Dict[str, Any] = {
                "model": current_model,
                "messages": messages,
            }
            if tools:
                call_kwargs["tools"] = tools
            reasoning_effort = os.getenv("LLM_REASONING_EFFORT", "low").strip()
            if reasoning_effort and provider["id"] == "gemini":
                call_kwargs["reasoning_effort"] = reasoning_effort

            # Try calling with retries on transient 429
            rate_limit_tries = 3
            model_succeeded = False
            for attempt in range(rate_limit_tries):
                try:
                    response = client.chat.completions.create(**call_kwargs)
                    return response
                except RateLimitError as rle:
                    err_msg = str(rle).lower()
                    # If daily free tier quota is exhausted, fail over to alternate Gemini models
                    if "resource_exhausted" in err_msg or "daily" in err_msg or "quota" in err_msg:
                        last_errors.append(f"{provider['name']} ({current_model}) Quota Exhausted: {rle}")
                        if provider["id"] == "gemini":
                            for alt in ("gemini-2.5-flash", "gemini-1.5-flash"):
                                if alt not in candidate_models:
                                    candidate_models.append(alt)
                        break
                    if attempt < rate_limit_tries - 1:
                        backoff = (2 ** attempt) * 0.5 + random.uniform(0.1, 0.4)
                        time.sleep(backoff)
                        continue
                    else:
                        last_errors.append(f"{provider['name']} ({current_model}) 429 RateLimit: {rle}")
                        break
                except APIError as apie:
                    # Model not found / access error -> discover active models or switch to recommended Gemini model
                    err_text = str(apie).lower()
                    if getattr(apie, "code", None) == "model_not_found" or getattr(apie, "status_code", None) == 404 or "404" in err_text or "does not exist" in err_text or "no longer available" in err_text:
                        last_errors.append(f"{provider['name']} ({current_model}) 404: {apie}")
                        if provider["id"] == "gemini" and current_model != "gemini-3.8-flash":
                            if "gemini-3.8-flash" not in candidate_models:
                                candidate_models.append("gemini-3.8-flash")
                        elif provider["id"] == "groq":
                            try:
                                active_models = [
                                    m.id for m in client.models.list().data
                                    if "whisper" not in m.id.lower() and "guard" not in m.id.lower() and "orpheus" not in m.id.lower() and "allam" not in m.id.lower()
                                ]
                                for am in active_models:
                                    if am not in candidate_models:
                                        candidate_models.append(am)
                            except Exception:
                                pass
                        break
                    last_errors.append(f"{provider['name']} ({current_model}) failed: {apie}")
                    break
                except Exception as exc:
                    last_errors.append(f"{provider['name']} ({current_model}) failed: {exc}")
                    break

    raise RuntimeError(f"All LLM providers failed. Errors: {'; '.join(last_errors)}")
