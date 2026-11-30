import json
import logging
import time
from typing import Any, Dict, Generator
import uuid
from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context
from pydantic import ValidationError
from google.genai import types

from ..agent.orchestrator import run_agent
from ..agent.prompts import build_system_prompt, build_user_prompt
from ..agent.verification import RunContext
from ..extensions import db, limiter
from ..llm.client import chat
from ..models import ToolLog, Trip
from ..schemas.trip_request import TripRequest

logger = logging.getLogger("travel_planner.api")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [travel_planner.api] %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

plan_bp = Blueprint("plan", __name__, url_prefix="/api")


def _estimate_token_cost(prompt_tokens: int, completion_tokens: int) -> float:
    """Estimates cost based on standard token pricing ($0.15/1M prompt, $0.60/1M completion)."""
    return (prompt_tokens * 0.00000015) + (completion_tokens * 0.00000060)


def _clean_json(obj: Any) -> Any:
    """Converts objects including Decimal and date into standard JSON-compatible primitives."""
    if obj is None:
        return None
    return json.loads(json.dumps(obj, default=str))


def _format_sse(event_type: str, data: Dict[str, Any]) -> str:
    """Formats an event and JSON payload according to Server-Sent Events specification."""
    payload = json.dumps(data, default=str, ensure_ascii=False)
    return f"event: {event_type}\ndata: {payload}\n\n"


def _serialize_final_payload(ev_data: Dict[str, Any], trip_id: str) -> Dict[str, Any]:
    """Normalizes final agent output (Pydantic models, BudgetCheckResult tuple, Decimal) into JSON dicts."""
    itin = ev_data.get("itinerary")
    itin_dict = _clean_json(
        itin.model_dump(mode="json") if hasattr(itin, "model_dump") else itin
    )
    verdict = ev_data.get("verdict")
    verdict_dict = _clean_json(
        verdict._asdict() if hasattr(verdict, "_asdict") else verdict
    )
    summary_dict = _clean_json(ev_data.get("summary", {}))

    out = dict(ev_data)
    out["trip_id"] = trip_id
    out["itinerary"] = itin_dict
    out["summary"] = summary_dict
    if verdict is not None:
        out["verdict"] = verdict_dict
    out["over_budget"] = bool(ev_data.get("over_budget", False))
    if "served_by" in ev_data:
        out["served_by"] = _clean_json(ev_data["served_by"])
        itin_dict["served_by"] = out["served_by"]
    return out


def _build_initial_context(trip: Trip, messages: list) -> RunContext:
    """Rebuilds RunContext from stored tool outputs in messages and prior itinerary items."""
    ctx = RunContext()
    for msg in messages or []:
        if isinstance(msg, dict) and msg.get("role") == "tool" and msg.get("name"):
            raw_content = msg.get("content")
            if isinstance(raw_content, str):
                try:
                    parsed = json.loads(raw_content)
                    ctx.record_tool_result(str(msg["name"]), parsed)
                except Exception:
                    pass
    if trip.itinerary and isinstance(trip.itinerary, dict):
        for d in trip.itinerary.get("days", []):
            for act in d.get("activities", []):
                if act.get("xid") and str(act["xid"]).strip() not in ctx.places:
                    ctx.places[str(act["xid"]).strip()] = act
            for itm in d.get("items", []):
                ev = itm.get("evidence")
                if ev and ev.get("url") and not ctx.has_url(str(ev["url"]).strip()):
                    ctx.web_results[str(ev["url"]).strip()] = str(ev.get("quote", ""))
    return ctx


@plan_bp.route("/plan", methods=["POST"])
@limiter.limit("5 per minute")
def create_plan():
    """POST /api/plan
    Validates trip request, runs the planning agent, streams SSE events,
    and persists the Trip and ToolLog telemetry into the database.
    """
    body = request.get_json(silent=True)
    if not body or not isinstance(body, dict):
        return jsonify({"error": "Request body must be a valid JSON object"}), 400

    try:
        trip_req = TripRequest.model_validate(body)
    except ValidationError as exc:
        clean_errors = [
            {"loc": list(e["loc"]), "msg": str(e["msg"]), "type": str(e["type"])}
            for e in exc.errors(include_url=False)
        ]
        return jsonify({
            "error": "Validation failed",
            "errors": clean_errors,
        }), 400

    trip_id = str(uuid.uuid4())
    app = current_app._get_current_object()
    llm_chat_fn = current_app.config.get("LLM_CHAT_FN", None)

    def sse_generator() -> Generator[str, None, None]:
        # Explicit app context guarantees database access inside the streaming thread
        with app.app_context():
            # Persist initial trip record
            trip = Trip(
                id=trip_id,
                request=_clean_json(trip_req.model_dump(mode="json")),
                messages=[],
            )
            db.session.add(trip)
            db.session.commit()

            step_counter = 0
            current_tool_start_time = None
            current_tool_name = None
            last_usage = {"prompt_tokens": 0, "completion_tokens": 0}

            agent_chat = None
            if llm_chat_fn is not None:
                def tracking_chat(contents=None, *args, **kwargs):
                    if contents is None and "prompt" in kwargs:
                        contents = [types.Content(role="user", parts=[types.Part.from_text(text=kwargs["prompt"])])]
                    resp = llm_chat_fn(contents=contents, *args, **kwargs)
                    if hasattr(resp, "usage_metadata") and resp.usage_metadata:
                        last_usage["prompt_tokens"] = getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
                        last_usage["completion_tokens"] = getattr(resp.usage_metadata, "candidates_token_count", 0) or 0
                    elif hasattr(resp, "usage") and resp.usage:
                        last_usage["prompt_tokens"] = getattr(resp.usage, "prompt_tokens", 0) or 0
                        last_usage["completion_tokens"] = getattr(resp.usage, "completion_tokens", 0) or 0
                    return resp
                agent_chat = tracking_chat

            try:
                yield ": connected\n\n"
                for event in run_agent(trip_req, llm_chat=agent_chat):
                    ev_type = event.get("type", "message")
                    ev_data = dict(event.get("data", {}))

                    if ev_type == "tool_start":
                        step_counter += 1
                        current_tool_start_time = time.time()
                        current_tool_name = ev_data.get("tool") or ev_data.get("name") or "unknown_tool"

                    elif ev_type == "tool_end":
                        t_name = ev_data.get("tool") or ev_data.get("name") or current_tool_name or "unknown"
                        latency_ms = (
                            int((time.time() - current_tool_start_time) * 1000)
                            if current_tool_start_time
                            else 0
                        )
                        p_tok = last_usage["prompt_tokens"]
                        c_tok = last_usage["completion_tokens"]
                        cost = _estimate_token_cost(p_tok, c_tok)

                        # Structured logging
                        logger.info(
                            "Trip %s | Step %d | Tool: %s | Latency: %dms | Tokens: prompt=%d, completion=%d | Cost: $%.6f",
                            trip_id,
                            step_counter,
                            t_name,
                            latency_ms,
                            p_tok,
                            c_tok,
                            cost,
                        )

                        # Save tool execution log
                        tool_log = ToolLog(
                            trip_id=trip_id,
                            step=step_counter,
                            tool=t_name,
                            latency_ms=latency_ms,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                        )
                        db.session.add(tool_log)
                        db.session.commit()
                        last_usage["prompt_tokens"] = 0
                        last_usage["completion_tokens"] = 0

                    elif ev_type == "final":
                        ev_data = _serialize_final_payload(ev_data, trip_id)
                        trip.itinerary = ev_data["itinerary"]
                        trip.summary = ev_data["summary"]
                        trip.over_budget = ev_data["over_budget"]
                        trip.messages = _clean_json(ev_data.get("messages", []))
                        db.session.commit()
                        logger.info("Trip %s finalized successfully (over_budget=%s)", trip_id, trip.over_budget)

                    # Stream event to client
                    yield _format_sse(ev_type, ev_data)

            except GeneratorExit:
                logger.info("Client disconnected from SSE stream for trip %s", trip_id)
                return
            except Exception as exc:
                logger.exception("Unexpected error streaming trip %s: %s", trip_id, exc)
                yield _format_sse("error", {"message": f"The AI service is busy or unavailable. Please retry. (request_id: {trip_id})"})
                return

    response = Response(
        stream_with_context(sse_generator()),
        mimetype="text/event-stream",
    )
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@plan_bp.route("/plan/<trip_id>", methods=["GET"])
def get_plan(trip_id: str):
    """GET /api/plan/<id>
    Retrieves stored trip details by ID (returns 404 if not found).
    """
    trip = db.session.get(Trip, trip_id)
    if not trip:
        return jsonify({"error": f"Trip '{trip_id}' not found"}), 404
    return jsonify(trip.to_dict()), 200


@plan_bp.route("/chat", methods=["POST"])
@limiter.limit("5 per minute")
def chat_edit():
    """POST /api/chat
    Loads stored Trip and conversation messages, appends the user's edit request,
    re-runs the planning loop, streams updated SSE events, and updates the Trip.
    """
    body = request.get_json(silent=True)
    if not body or not isinstance(body, dict):
        return jsonify({"error": "Request body must be a valid JSON object"}), 400

    trip_id = body.get("trip_id") or body.get("id")
    user_message = body.get("message")

    if not trip_id or not str(trip_id).strip():
        return jsonify({"error": "'trip_id' is required"}), 400
    if not user_message or not str(user_message).strip():
        return jsonify({"error": "'message' is required"}), 400

    trip = db.session.get(Trip, str(trip_id).strip())
    if not trip:
        return jsonify({"error": f"Trip '{trip_id}' not found"}), 404

    try:
        trip_req = TripRequest.model_validate(trip.request)
    except Exception as exc:
        return jsonify({"error": f"Stored trip request is invalid: {exc}"}), 500

    # Build updated conversation history
    messages = list(trip.messages or [])
    if not messages:
        messages = [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": build_user_prompt(trip_req)},
        ]
    messages.append({"role": "user", "content": str(user_message).strip()})

    # Rebuild RunContext from stored tool outputs + prior itinerary so follow-up edits retain all places, quotes, and weather
    initial_ctx = _build_initial_context(trip, messages)

    app = current_app._get_current_object()
    llm_chat_fn = current_app.config.get("LLM_CHAT_FN", None)

    def sse_chat_generator() -> Generator[str, None, None]:
        with app.app_context():
            live_trip = db.session.get(Trip, trip.id)
            step_counter = (
                max([log.step for log in live_trip.tool_logs], default=0)
                if live_trip and live_trip.tool_logs
                else 0
            )
            current_tool_start_time = None
            current_tool_name = None
            last_usage = {"prompt_tokens": 0, "completion_tokens": 0}

            agent_chat = None
            if llm_chat_fn is not None:
                def tracking_chat(contents=None, *args, **kwargs):
                    if contents is None and "prompt" in kwargs:
                        contents = [types.Content(role="user", parts=[types.Part.from_text(text=kwargs["prompt"])])]
                    resp = llm_chat_fn(contents=contents, *args, **kwargs)
                    if hasattr(resp, "usage_metadata") and resp.usage_metadata:
                        last_usage["prompt_tokens"] = getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
                        last_usage["completion_tokens"] = getattr(resp.usage_metadata, "candidates_token_count", 0) or 0
                    elif hasattr(resp, "usage") and resp.usage:
                        last_usage["prompt_tokens"] = getattr(resp.usage, "prompt_tokens", 0) or 0
                        last_usage["completion_tokens"] = getattr(resp.usage, "completion_tokens", 0) or 0
                    return resp
                agent_chat = tracking_chat

            try:
                yield ": connected\n\n"
                for event in run_agent(
                    trip_req,
                    llm_chat=agent_chat,
                    initial_messages=messages,
                    run_context=initial_ctx,
                ):
                    ev_type = event.get("type", "message")
                    ev_data = dict(event.get("data", {}))

                    if ev_type == "tool_start":
                        step_counter += 1
                        current_tool_start_time = time.time()
                        current_tool_name = ev_data.get("tool") or ev_data.get("name") or "unknown_tool"

                    elif ev_type == "tool_end":
                        t_name = ev_data.get("tool") or ev_data.get("name") or current_tool_name or "unknown"
                        latency_ms = (
                            int((time.time() - current_tool_start_time) * 1000)
                            if current_tool_start_time
                            else 0
                        )
                        p_tok = last_usage["prompt_tokens"]
                        c_tok = last_usage["completion_tokens"]
                        cost = _estimate_token_cost(p_tok, c_tok)

                        logger.info(
                            "Chat Edit Trip %s | Step %d | Tool: %s | Latency: %dms | Tokens: prompt=%d, completion=%d | Cost: $%.6f",
                            trip.id,
                            step_counter,
                            t_name,
                            latency_ms,
                            p_tok,
                            c_tok,
                            cost,
                        )

                        tool_log = ToolLog(
                            trip_id=trip.id,
                            step=step_counter,
                            tool=t_name,
                            latency_ms=latency_ms,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                        )
                        db.session.add(tool_log)
                        db.session.commit()
                        last_usage["prompt_tokens"] = 0
                        last_usage["completion_tokens"] = 0

                    elif ev_type == "final":
                        ev_data = _serialize_final_payload(ev_data, trip.id)
                        if live_trip:
                            live_trip.itinerary = ev_data["itinerary"]
                            live_trip.summary = ev_data["summary"]
                            live_trip.over_budget = ev_data["over_budget"]
                            live_trip.messages = _clean_json(ev_data.get("messages", messages))
                            db.session.commit()
                        logger.info("Chat edit for Trip %s finalized successfully", trip.id)

                    yield _format_sse(ev_type, ev_data)

            except GeneratorExit:
                logger.info("Client disconnected from chat SSE stream for trip %s", trip.id)
                return
            except Exception as exc:
                logger.exception("Unexpected error in chat stream for trip %s: %s", trip.id, exc)
                yield _format_sse("error", {"message": f"The AI service is busy or unavailable. Please retry. (request_id: {trip.id})"})
                return

    response = Response(
        stream_with_context(sse_chat_generator()),
        mimetype="text/event-stream",
    )
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response
