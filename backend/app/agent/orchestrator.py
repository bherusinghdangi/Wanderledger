import json
from typing import Any, Dict, Generator, List, Optional, Union
from ..config import Config
from ..schemas.trip_request import TripRequest
from ..schemas.itinerary import Itinerary
from ..budget.engine import summarize, check_budget
from ..tools.currency import get_rates
from .tool_registry import TOOL_SCHEMAS, dispatch
from .verification import RunContext, verify_activity, verify_evidence
from .prompts import build_system_prompt, build_user_prompt
from ..llm.client import chat


def _extract_tool_call_info(tc: Any):
    """Safely extracts id, name, args dict, and raw json string from a tool call."""
    if isinstance(tc, dict):
        call_id = tc.get("id", "call_default")
        fn = tc.get("function", {})
        if isinstance(fn, dict):
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
        else:
            name = getattr(fn, "name", "")
            raw_args = getattr(fn, "arguments", "{}")
    else:
        call_id = getattr(tc, "id", "call_default")
        fn = getattr(tc, "function", None)
        name = getattr(fn, "name", "") if fn else ""
        raw_args = getattr(fn, "arguments", "{}") if fn else "{}"

    if isinstance(raw_args, dict):
        tool_args = raw_args
        raw_json_str = json.dumps(raw_args, default=str)
    else:
        raw_json_str = str(raw_args) if raw_args is not None else "{}"
        try:
            tool_args = json.loads(raw_json_str) if raw_json_str else {}
        except Exception as exc:
            tool_args = {"__parse_error__": str(exc), "raw": raw_json_str}

    return call_id, name, tool_args, raw_json_str


def _extract_tool_call_extra(tc: Any) -> Any:
    """Extracts provider-specific extra_content (e.g., Gemini thought_signature) if present."""
    if isinstance(tc, dict):
        extra = tc.get("extra_content")
        if extra is None and tc.get("thought_signature"):
            extra = {"thought_signature": tc.get("thought_signature")}
    else:
        extra = getattr(tc, "extra_content", None)
        if extra is None:
            model_extra = getattr(tc, "model_extra", None)
            if isinstance(model_extra, dict):
                extra = model_extra.get("extra_content")
                if extra is None and model_extra.get("thought_signature"):
                    extra = {"thought_signature": model_extra.get("thought_signature")}
        if extra is None:
            sig = getattr(tc, "thought_signature", None)
            if sig:
                extra = {"thought_signature": sig}
    return extra if isinstance(extra, dict) else None


def _extract_thought_signature(tc: Any) -> Optional[str]:
    """Finds thought_signature in tc, tc.function, model_extra, or extra_content."""
    for obj in [tc, getattr(tc, "function", None) if not isinstance(tc, dict) else tc.get("function")]:
        if obj is None:
            continue
        if isinstance(obj, dict):
            if obj.get("thought_signature"):
                return str(obj["thought_signature"])
            extra = obj.get("extra_content")
            if isinstance(extra, dict) and extra.get("thought_signature"):
                return str(extra["thought_signature"])
        else:
            sig = getattr(obj, "thought_signature", None)
            if sig:
                return str(sig)
            model_extra = getattr(obj, "model_extra", None)
            if isinstance(model_extra, dict):
                if model_extra.get("thought_signature"):
                    return str(model_extra["thought_signature"])
                extra = model_extra.get("extra_content")
                if isinstance(extra, dict) and extra.get("thought_signature"):
                    return str(extra["thought_signature"])
    return None


def _parse_json_container(val: Any) -> Any:
    """Parses JSON-stringified list/object values emitted by some OpenAI-compat providers."""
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
    """Normalizes structural fields of submit_itinerary without altering text fields like quote/reason."""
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


def _extract_message_and_tools(response: Any):
    """Safely extracts message content and tool_calls list from an OpenAI-format response."""
    if isinstance(response, dict):
        choices = response.get("choices", [])
        first_choice = choices[0] if choices else {}
        if isinstance(first_choice, dict):
            msg = first_choice.get("message", {})
        else:
            msg = getattr(first_choice, "message", None)
    else:
        choices = getattr(response, "choices", [])
        first_choice = choices[0] if choices else None
        if isinstance(first_choice, dict):
            msg = first_choice.get("message", {})
        else:
            msg = getattr(first_choice, "message", None) if first_choice else None

    if msg is None:
        return "", None

    if isinstance(msg, dict):
        content = msg.get("content") or ""
        tool_calls = msg.get("tool_calls")
    else:
        content = getattr(msg, "content", "") or ""
        tool_calls = getattr(msg, "tool_calls", None)

    return content, tool_calls


def run_agent(
    req: Union[TripRequest, Dict[str, Any]],
    llm_chat: Any = chat,
    max_steps: Optional[int] = None,
    max_replans: Optional[int] = None,
    allow_llm_estimates: Optional[bool] = None,
    initial_messages: Optional[List[Dict[str, Any]]] = None,
    run_context: Optional[RunContext] = None,
) -> Generator[Dict[str, Any], None, None]:
    """Autonomous ReAct agent orchestrator for travel itinerary and budget planning.
    Yields events:
      - {"type": "tool_start", "data": {"tool": name, "args": args}}
      - {"type": "tool_end", "data": {"tool": name, "result": result}}
      - {"type": "replan", "data": {"replan_count": int, "over_by": Decimal, "instruction": str}}
      - {"type": "final", "data": {"itinerary": Itinerary, "summary": SummaryResult, "verdict": BudgetCheckResult, "over_budget": bool}}
      - {"type": "error", "data": {"message": str}}
    """
    if isinstance(req, dict):
        req = TripRequest.model_validate(req)

    if max_steps is None:
        max_steps = int(getattr(Config, "MAX_STEPS", 8))
    if max_replans is None:
        max_replans = int(getattr(Config, "MAX_REPLANS", 2))
    if allow_llm_estimates is None:
        allow_llm_estimates = bool(getattr(Config, "ALLOW_LLM_ESTIMATES", True))

    ctx = run_context if run_context is not None else RunContext()
    ctx.trip_start = req.start_date
    ctx.trip_end = req.end_date
    replan_count = 0
    if initial_messages:
        messages: List[Dict[str, Any]] = list(initial_messages)
    else:
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": build_user_prompt(req)},
        ]

    for step in range(max_steps):
        try:
            response = llm_chat(messages, tools=TOOL_SCHEMAS)
        except Exception as exc:
            yield {
                "type": "error",
                "data": {"message": f"LLM provider error: {exc}"},
            }
            return

        content, tool_calls = _extract_message_and_tools(response)

        # Handle reply with no tool call (nudge it to call submit_itinerary)
        if not tool_calls:
            messages.append({"role": "assistant", "content": content})
            messages.append({
                "role": "user",
                "content": (
                    "Please continue planning and call submit_itinerary with your completed itinerary, "
                    "or call research tools if you need more information."
                ),
            })
            continue

        # Record assistant tool call message
        assistant_entry: Dict[str, Any] = {
            "role": "assistant",
            "content": content if content else None,
            "tool_calls": [],
        }
        for tc in tool_calls:
            tc_id, tc_name, _, raw_json_str = _extract_tool_call_info(tc)
            tc_entry: Dict[str, Any] = {
                "id": tc_id,
                "type": "function",
                "function": {
                    "name": tc_name,
                    "arguments": raw_json_str,
                },
            }
            sig = _extract_thought_signature(tc)
            if sig:
                tc_entry["thought_signature"] = sig
                tc_entry["function"]["thought_signature"] = sig
                tc_entry["extra_content"] = {"thought_signature": sig}
            else:
                extra_content = _extract_tool_call_extra(tc)
                if extra_content:
                    tc_entry["extra_content"] = extra_content
            assistant_entry["tool_calls"].append(tc_entry)
        messages.append(assistant_entry)

        # Process each tool call
        for tc in tool_calls:
            call_id, tool_name, tool_args, _ = _extract_tool_call_info(tc)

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
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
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
                            ev_errs = verify_evidence(item, ctx, trip_start=req.start_date, trip_end=req.end_date)
                            verification_failures.extend(ev_errs)

                if verification_failures:
                    tool_result = {
                        "error": "Itinerary verification failed:\n" + "\n".join(verification_failures)
                    }
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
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
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
                    })
                    continue

                # Step 4d: Code attaches weather from RunContext and fetches rates with get_rates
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

                rates = get_rates(itinerary)
                if isinstance(rates, dict) and "error" in rates:
                    tool_result = {"error": f"Currency exchange rate error: {rates['error']}"}
                    yield {
                        "type": "tool_end",
                        "data": {"tool": tool_name, "name": tool_name, "result": tool_result},
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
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
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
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
                        "data": {
                            "tool": tool_name,
                            "name": tool_name,
                            "result": tool_result,
                        },
                    }
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool_name,
                        "content": json.dumps(tool_result, default=str, ensure_ascii=False),
                    })
                    continue

                # Finished (either within budget, OR over budget after max_replans reached)
                tool_result = {"ok": True, "over_budget": is_over}
                messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": tool_name,
                    "content": json.dumps(tool_result, default=str, ensure_ascii=False),
                })
                yield {
                    "type": "tool_end",
                    "data": {
                        "tool": tool_name,
                        "name": tool_name,
                        "result": tool_result,
                    },
                }
                yield {
                    "type": "final",
                    "data": {
                        "itinerary": itinerary,
                        "summary": summary,
                        "verdict": verdict,
                        "over_budget": is_over,
                        "messages": messages,
                    },
                }
                return

            else:
                # Normal research tool dispatch
                result = dispatch(tool_name, tool_args)
                ctx.record_tool_result(tool_name, result)
                yield {
                    "type": "tool_end",
                    "data": {
                        "tool": tool_name,
                        "name": tool_name,
                        "result": result,
                    },
                }
                messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": tool_name,
                    "content": json.dumps(result, default=str, ensure_ascii=False),
                })

        # Nudge agent to submit if approaching step limit
        if step == max_steps - 2:
            messages.append({
                "role": "user",
                "content": (
                    "Notice: You are approaching the step limit. In your next turn, you MUST call submit_itinerary "
                    "with your complete itinerary for the entire trip using the places and price quotes gathered so far."
                ),
            })

    # MAX_STEPS exceeded without completing
    yield {
        "type": "error",
        "data": {
            "message": f"Maximum steps ({max_steps}) exceeded without submitting a final itinerary.",
            "messages": messages,
        },
    }
