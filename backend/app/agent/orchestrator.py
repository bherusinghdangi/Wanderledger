from decimal import Decimal
import json
import logging
import os
from typing import Any, Dict, Generator, List, Optional, Union
import uuid

from google.genai import types
from ..budget.engine import check_budget, summarize
from ..config import Config
from ..llm.client import generate_content
from ..schemas.itinerary import Itinerary
from ..schemas.trip_request import TripRequest
from ..tools.currency import get_rates
from .prompts import build_system_prompt, build_user_prompt
from .tool_registry import dispatch, get_gemini_tools
from .verification import RunContext, verify_activity, verify_evidence

logger = logging.getLogger("travel_planner.orchestrator")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [travel_planner.orchestrator] %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def _parse_json_container(val: Any) -> Any:
    """Parses JSON-stringified list/object values emitted by some LLM providers."""
    if isinstance(val, str):
        s = val.strip()
        if s.startswith(("[", "{")):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, (list, dict)):
                    return parsed
            except Exception:
                pass
    return val


def _normalize_submit_args(args: Any) -> Any:
    """Normalizes structural fields of submit_itinerary without altering text fields."""
    if not isinstance(args, dict):
        return args
    out = dict(args)
    for top_key in ("days", "unpriced"):
        if top_key in out:
            out[top_key] = _parse_json_container(out[top_key])
    if isinstance(out.get("days"), list):
        clean_days = []
        for day in out["days"]:
            d = _parse_json_container(day)
            if isinstance(d, dict):
                d = dict(d)
                for day_key in ("activities", "items"):
                    if day_key in d:
                        d[day_key] = _parse_json_container(d[day_key])
                if isinstance(d.get("items"), list):
                    clean_items = []
                    for itm in d["items"]:
                        it = _parse_json_container(itm)
                        if isinstance(it, dict) and "evidence" in it:
                            it = dict(it)
                            ev = _parse_json_container(it["evidence"])
                            if it.get("source") == "llm_estimate" and isinstance(ev, dict) and not ev:
                                ev = None
                            it["evidence"] = ev
                        clean_items.append(it)
                    d["items"] = clean_items
            clean_days.append(d)
        out["days"] = clean_days
    return out


def _run_single_attempt(
    model_name: str,
    req: TripRequest,
    llm_generate: Any,
    max_steps: int,
    max_replans: int,
    allow_llm_estimates: bool,
    gemini_tools: List[types.Tool],
    max_output_tokens: int,
    initial_contents: Optional[List[types.Content]] = None,
    initial_context: Optional[RunContext] = None,
    initial_messages: Optional[List[Dict[str, Any]]] = None,
) -> Generator[Dict[str, Any], None, None]:
    """Executes a single end-to-end agent planning attempt on a specific Gemini model."""
    ctx = initial_context if initial_context is not None else RunContext()
    ctx.trip_start = req.start_date
    ctx.trip_end = req.end_date

    user_prompt_text = build_user_prompt(req)
    system_prompt_text = build_system_prompt()

    # Conversation history: raw types.Content objects kept unchanged
    if initial_contents:
        raw_contents: List[types.Content] = list(initial_contents)
        normalized_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt_text},
            {"role": "user", "content": user_prompt_text},
        ]
    elif initial_messages:
        raw_contents = []
        for msg in initial_messages:
            role = msg.get("role")
            content = msg.get("content") or ""
            if role == "user":
                raw_contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=content)])
                )
            elif role == "assistant":
                parts = []
                if content:
                    parts.append(types.Part.from_text(text=content))
                if msg.get("tool_calls"):
                    for tc in msg["tool_calls"]:
                        tc_name = tc.get("name") or (tc.get("function", {}).get("name") if isinstance(tc.get("function"), dict) else None)
                        tc_args = tc.get("args") or (tc.get("function", {}).get("arguments") if isinstance(tc.get("function"), dict) else {})
                        if isinstance(tc_args, str):
                            try:
                                tc_args = json.loads(tc_args)
                            except Exception:
                                pass
                        if tc_name:
                            p = types.Part.from_function_call(name=tc_name, args=tc_args)
                            if tc.get("id"):
                                p.function_call.id = tc["id"]
                            parts.append(p)
                if parts:
                    raw_contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                tool_name = msg.get("name") or "tool"
                tool_res = msg.get("content")
                try:
                    tool_res_obj = json.loads(tool_res) if isinstance(tool_res, str) else tool_res
                except Exception:
                    tool_res_obj = {"result": tool_res}
                raw_contents.append(
                    types.Content(role="user", parts=[types.Part.from_function_response(name=tool_name, response=tool_res_obj)])
                )
        normalized_messages = list(initial_messages)
    else:
        raw_contents = [
            types.Content(role="user", parts=[types.Part.from_text(text=user_prompt_text)])
        ]
        normalized_messages = [
            {"role": "system", "content": system_prompt_text},
            {"role": "user", "content": user_prompt_text},
        ]

    replan_count = 0
    retried_short_output = False

    for step in range(max_steps):
        response = llm_generate(
            contents=raw_contents,
            model=model_name,
            tools=gemini_tools,
            system_instruction=system_prompt_text,
            max_output_tokens=max_output_tokens,
        )

        candidate = response.candidates[0] if response.candidates else None
        if not candidate:
            raise RuntimeError(f"Gemini returned no candidates on model {model_name}")

        finish_reason = getattr(candidate, "finish_reason", None)
        finish_reason_str = str(finish_reason).upper() if finish_reason else ""
        is_max_tokens = (
            finish_reason == types.FinishReason.MAX_TOKENS
            or "MAX_TOKENS" in finish_reason_str
        )

        # Extract function calls from candidate content parts in exact order
        function_calls = []
        has_malformed_args = False
        if candidate.content and candidate.content.parts:
            for part in candidate.content.parts:
                if part.function_call:
                    function_calls.append(part.function_call)
                    if not isinstance(part.function_call.args, dict):
                        has_malformed_args = True

        # Requirement 6: Check finish reason or malformed args; send one corrective message and retry once
        if (is_max_tokens or has_malformed_args) and not retried_short_output:
            logger.warning(
                "Gemini output cut off or args malformed on model %s (finish_reason=%s). Retrying once with corrective message.",
                model_name,
                finish_reason,
            )
            retried_short_output = True
            if candidate.content:
                raw_contents.append(candidate.content)
            corrective_msg = "shorter: at most 6 items per day, names under 60 characters"
            raw_contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=corrective_msg)])
            )
            normalized_messages.append({"role": "user", "content": corrective_msg})
            continue

        # Handle reply with no function calls (nudge to submit or research)
        if not function_calls:
            text_reply = ""
            if candidate.content and candidate.content.parts:
                text_reply = "".join(p.text for p in candidate.content.parts if getattr(p, "text", None))
            if candidate.content:
                raw_contents.append(candidate.content)
            nudge_msg = (
                "Please continue planning and call submit_itinerary with your completed itinerary, "
                "or call research tools if you need more information."
            )
            raw_contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=nudge_msg)])
            )
            normalized_messages.append({"role": "assistant", "content": text_reply})
            normalized_messages.append({"role": "user", "content": nudge_msg})
            continue

        # Requirement 3: Keep the model's response Content exactly as returned (all parts including thought_signature)
        # Store the raw candidate.content directly in raw_contents history.
        raw_contents.append(candidate.content)

        # Normalized copy for logging/testing
        model_text = None
        if candidate.content and candidate.content.parts:
            text_list = [p.text for p in candidate.content.parts if getattr(p, "text", None)]
            if text_list:
                model_text = "".join(text_list)

        normalized_messages.append({
            "role": "assistant",
            "content": model_text,
            "tool_calls": [
                {
                    "id": getattr(fc, "id", None) or f"call_{fc.name}",
                    "name": fc.name,
                    "args": fc.args,
                }
                for fc in function_calls
            ],
        })

        # Process function calls in exact order
        user_response_parts: List[types.Part] = []
        itinerary_submitted = False
        itinerary_final_data: Optional[Dict[str, Any]] = None

        for fc in function_calls:
            tool_name = fc.name
            tool_args = dict(fc.args) if isinstance(fc.args, dict) else {}
            call_id = getattr(fc, "id", None) or f"call_{tool_name}"

            yield {
                "type": "tool_start",
                "data": {
                    "tool": tool_name,
                    "name": tool_name,
                    "args": tool_args,
                    "arguments": tool_args,
                },
            }

            if tool_name == "submit_itinerary":
                # Step 4a: Pydantic validation
                try:
                    itinerary = Itinerary.model_validate(_normalize_submit_args(tool_args))
                except Exception as exc:
                    tool_result = {"error": f"Itinerary schema validation failed: {exc}"}
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                # Step 4b: verify_activity and verify_evidence
                verification_failures: List[str] = []
                for day in itinerary.days:
                    for act in day.activities:
                        act_errs = verify_activity(act, ctx)
                        verification_failures.extend(act_errs)
                    for item in day.items:
                        if item.source == "web":
                            ev_errs = verify_evidence(
                                item, ctx, trip_start=req.start_date, trip_end=req.end_date
                            )
                            verification_failures.extend(ev_errs)

                if verification_failures:
                    tool_result = {
                        "error": "Itinerary verification failed:\n" + "\n".join(verification_failures)
                    }
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                # Step 4c: llm_estimate items check against ALLOW_LLM_ESTIMATES
                has_estimates = any(
                    item.source == "llm_estimate"
                    for day in itinerary.days
                    for item in day.items
                )
                if has_estimates and not allow_llm_estimates:
                    tool_result = {
                        "error": (
                            "LLM estimates are not allowed (ALLOW_LLM_ESTIMATES is false). "
                            "Please move all estimated items to 'unpriced' with a reason, "
                            "or verify them with search_prices."
                        )
                    }
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                # Step 4d: Attach weather forecast
                weather_forecast = ctx.weather
                for day in itinerary.days:
                    day_weather = None
                    if weather_forecast and isinstance(weather_forecast, dict) and "daily" in weather_forecast:
                        daily = weather_forecast.get("daily", {})
                        times = daily.get("time", [])
                        idx = None
                        if day.date and str(day.date) in times:
                            idx = times.index(str(day.date))
                        elif 0 <= (day.day - 1) < len(times):
                            idx = day.day - 1

                        if idx is not None and idx < len(times):
                            day_weather = {
                                "date": times[idx],
                                "temp_max": (
                                    daily.get("temperature_2m_max", [None])[idx]
                                    if idx < len(daily.get("temperature_2m_max", []))
                                    else None
                                ),
                                "temp_min": (
                                    daily.get("temperature_2m_min", [None])[idx]
                                    if idx < len(daily.get("temperature_2m_min", []))
                                    else None
                                ),
                                "precipitation_prob": (
                                    daily.get("precipitation_probability_max", [None])[idx]
                                    if idx < len(daily.get("precipitation_probability_max", []))
                                    else None
                                ),
                                "weathercode": (
                                    daily.get("weathercode", [None])[idx]
                                    if idx < len(daily.get("weathercode", []))
                                    else None
                                ),
                            }
                    if day_weather is None:
                        day_weather = {"forecast": None, "note": "No weather forecast available"}
                    day.weather = day_weather

                # Currency conversion rates
                rates = get_rates(itinerary)
                if isinstance(rates, dict) and "error" in rates:
                    tool_result = {"error": f"Currency exchange rate error: {rates['error']}"}
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                # Step 4e: summarize and check_budget
                try:
                    summary = summarize(itinerary, rates, req.travelers)
                    verdict = check_budget(summary.total, req.budget)
                except Exception as exc:
                    tool_result = {"error": f"Budget calculation error: {exc}"}
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                is_over = not verdict.within_budget
                if is_over and replan_count < max_replans:
                    replan_count += 1
                    yield {
                        "type": "replan",
                        "data": {
                            "replan_count": replan_count,
                            "over_by": verdict.over_by,
                            "instruction": "revise and resubmit",
                        },
                    }
                    tool_result = {
                        "ok": False,
                        "over_by": str(verdict.over_by),
                        "instruction": "revise and resubmit",
                    }
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    user_response_parts.append(
                        types.Part.from_function_response(name=tool_name, response=tool_result)
                    )
                    normalized_messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str),
                    })
                    continue

                # Successful final itinerary
                tool_result = {"ok": True, "over_budget": is_over}
                yield {
                    "type": "tool_end",
                    "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                }
                user_response_parts.append(
                    types.Part.from_function_response(name=tool_name, response=tool_result)
                )
                normalized_messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": tool_name,
                    "content": json.dumps(tool_result, default=str),
                })
                itinerary_submitted = True
                itinerary_final_data = {
                    "itinerary": itinerary,
                    "summary": summary,
                    "verdict": verdict,
                    "over_budget": is_over,
                    "model": model_name,
                    "model_used": model_name,
                    "messages": normalized_messages,
                }
                break

            else:
                # Normal research tool dispatch
                result = dispatch(tool_name, tool_args)
                ctx.record_tool_result(tool_name, result)
                yield {
                    "type": "tool_end",
                    "data": {"tool": tool_name, "name": tool_name, "result": result},
                }
                user_response_parts.append(
                    types.Part.from_function_response(
                        name=tool_name,
                        response=result if isinstance(result, dict) else {"result": result},
                    )
                )
                normalized_messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": tool_name,
                    "content": json.dumps(result, default=str),
                })

        # Replay one user Content with all function responses in the same order
        raw_contents.append(types.Content(role="user", parts=user_response_parts))

        if itinerary_submitted and itinerary_final_data is not None:
            yield {
                "type": "final",
                "data": itinerary_final_data,
            }
            return

        # Nudge agent to submit if approaching step limit
        if step == max_steps - 2:
            nudge_limit = (
                "Notice: You are approaching the step limit. In your next turn, you MUST call submit_itinerary "
                "with your complete itinerary for the entire trip using the places and price quotes gathered so far."
            )
            raw_contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=nudge_limit)])
            )
            normalized_messages.append({"role": "user", "content": nudge_limit})

    yield {
        "type": "error",
        "data": {
            "message": f"Maximum steps ({max_steps}) exceeded without submitting a final itinerary.",
        },
    }
    return


def run_agent(
    req: Union[TripRequest, Dict[str, Any]],
    llm_chat: Any = None,
    max_steps: Optional[int] = None,
    max_replans: Optional[int] = None,
    allow_llm_estimates: Optional[bool] = None,
    initial_messages: Optional[List[Any]] = None,
    run_context: Optional[RunContext] = None,
    model: Optional[str] = None,
) -> Generator[Dict[str, Any], None, None]:
    """Autonomous Gemini agent orchestrator with run-level failover.
    - Uses official google-genai SDK.
    - If primary model fails or exhausts retries, restarts the run from scratch on FALLBACK_MODEL.
    - Yields events: tool_start, tool_end, replan, final, error.
    """
    if isinstance(req, dict):
        req = TripRequest.model_validate(req)

    steps_limit = int(max_steps if max_steps is not None else getattr(Config, "MAX_STEPS", 8))
    replans_limit = int(max_replans if max_replans is not None else getattr(Config, "MAX_REPLANS", 2))
    estimates_allowed = bool(
        allow_llm_estimates if allow_llm_estimates is not None else getattr(Config, "ALLOW_LLM_ESTIMATES", True)
    )
    max_tokens = int(getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 8192))
    gemini_tools = get_gemini_tools()

    llm_func = llm_chat if llm_chat is not None else generate_content

    # Determine primary and fallback models
    primary_model = (
        model
        or os.getenv("LLM_MODEL")
        or getattr(Config, "LLM_MODEL", "")
    )
    fallback_model = (
        os.getenv("FALLBACK_MODEL")
        or getattr(Config, "FALLBACK_MODEL", "")
    )

    models_to_try: List[str] = []
    if primary_model:
        models_to_try.append(primary_model)
    if fallback_model and fallback_model not in models_to_try:
        models_to_try.append(fallback_model)

    if not models_to_try:
        req_id = getattr(req, "id", None) or uuid.uuid4().hex[:8]
        yield {
            "type": "error",
            "data": {
                "message": f"The AI service is busy or unavailable. Please retry. (request_id: {req_id})",
                "request_id": req_id,
            },
        }
        return

    for model_idx, current_model in enumerate(models_to_try):
        is_fallback = model_idx > 0
        if is_fallback:
            logger.warning(
                "Primary model failed. Restarting agent run from scratch on fallback model: %s",
                current_model,
            )
            yield {
                "type": "replan",
                "data": {
                    "replan_count": 0,
                    "over_by": Decimal("0.00"),
                    "instruction": f"Primary model failed. Restarting planning on fallback model: {current_model}",
                },
            }

        try:
            # Fresh start: fresh history and fresh RunContext for every run attempt
            for event in _run_single_attempt(
                model_name=current_model,
                req=req,
                llm_generate=llm_func,
                max_steps=steps_limit,
                max_replans=replans_limit,
                allow_llm_estimates=estimates_allowed,
                gemini_tools=gemini_tools,
                max_output_tokens=max_tokens,
                initial_context=run_context if not is_fallback else None,
                initial_messages=initial_messages if not is_fallback else None,
            ):
                yield event
            return  # Run completed successfully on this model

        except Exception as exc:
            logger.error(
                "Run on model %s failed: %s",
                current_model,
                exc,
                exc_info=True,
            )
            if model_idx == len(models_to_try) - 1:
                # All models failed; emit clean client-facing error with request_id (no provider details!)
                req_id = getattr(req, "id", None) or uuid.uuid4().hex[:8]
                yield {
                    "type": "error",
                    "data": {
                        "message": f"The AI service is busy or unavailable. Please retry. (request_id: {req_id})",
                        "request_id": req_id,
                    },
                }
                return
