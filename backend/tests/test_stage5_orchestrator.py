import copy
from datetime import date, timedelta
from decimal import Decimal
import json
from unittest.mock import MagicMock, patch
import pytest

from google.genai import types
from app.agent.orchestrator import run_agent
from app.config import Config
from app.schemas.trip_request import TripRequest


# ==================== SCRIPTED FAKE LLM ====================

class MockFunction:
    def __init__(self, name: str, arguments: dict):
        self.name = name
        self.arguments = json.dumps(arguments) if isinstance(arguments, dict) else str(arguments)


class MockToolCall:
    def __init__(self, name: str, arguments: dict, call_id: str = "call_1"):
        self.id = call_id
        self.type = "function"
        self.name = name
        self.arguments = arguments
        self.function = MockFunction(name, arguments)


def make_mock_gemini_response(content: str = "", tool_calls=None, finish_reason=types.FinishReason.STOP):
    parts = []
    if content:
        parts.append(types.Part.from_text(text=content))
    if tool_calls:
        for tc in tool_calls:
            if isinstance(tc, types.Part):
                parts.append(tc)
            elif hasattr(tc, "function"):
                name = tc.function.name
                raw_args = tc.function.arguments
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                p = types.Part.from_function_call(name=name, args=args)
                if hasattr(tc, "id"):
                    p.function_call.id = tc.id
                parts.append(p)
            elif isinstance(tc, (list, tuple)):
                parts.append(types.Part.from_function_call(name=tc[0], args=tc[1]))
            elif isinstance(tc, dict):
                parts.append(types.Part.from_function_call(name=tc.get("name"), args=tc.get("args", {})))

    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=parts),
                finish_reason=finish_reason,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=20,
            candidates_token_count=30,
            total_token_count=50,
        ),
    )


class MockResponse:
    def __new__(cls, content: str = "", tool_calls=None, finish_reason=types.FinishReason.STOP):
        return make_mock_gemini_response(content=content, tool_calls=tool_calls, finish_reason=finish_reason)


class ScriptedLLM:
    """Scripted fake LLM injected via llm_chat for deterministic tests without network."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, contents=None, model=None, tools=None, system_instruction=None, max_output_tokens=None, **kwargs):
        messages = kwargs.get("messages")
        if messages is None and contents:
            messages = []
            for c in contents:
                msg_dict = {"role": getattr(c, "role", "user")}
                parts_text = []
                for p in getattr(c, "parts", []):
                    if getattr(p, "text", None):
                        parts_text.append(p.text)
                    elif getattr(p, "function_call", None):
                        msg_dict.setdefault("tool_calls", []).append({
                            "id": getattr(p.function_call, "id", None) or f"call_{p.function_call.name}",
                            "name": p.function_call.name,
                            "args": p.function_call.args,
                        })
                    elif getattr(p, "function_response", None):
                        msg_dict["name"] = p.function_response.name
                        msg_dict["response"] = p.function_response.response
                msg_dict["content"] = "".join(parts_text) if parts_text else None
                messages.append(msg_dict)

        self.calls.append({
            "contents": list(contents) if contents else [],
            "messages": messages or [],
            "model": model,
            "tools": tools,
            "system_instruction": system_instruction,
            "max_output_tokens": max_output_tokens,
            **kwargs,
        })
        if not self.responses:
            raise RuntimeError("ScriptedLLM ran out of scripted responses")
        resp = self.responses.pop(0)
        if callable(resp):
            return resp(contents=contents, model=model, tools=tools, **kwargs)
        return resp


# ==================== FIXTURES & DATA ====================

@pytest.fixture
def sample_request():
    return TripRequest(
        origin="London",
        destination="Paris",
        start_date=date.today() + timedelta(days=5),
        end_date=date.today() + timedelta(days=7),
        budget=Decimal("1500.00"),
        currency="USD",
        travelers=2,
        interests=["museums", "art"],
        style="mid",
    )


def make_mock_dispatch():
    def mock_dispatch(name, args):
        if name == "get_weather":
            return {
                "city": args.get("city", "Paris"),
                "daily": {
                    "time": ["2026-06-01", "2026-06-02", "2026-06-03"],
                    "temperature_2m_max": [24.0, 25.5, 23.0],
                    "temperature_2m_min": [15.0, 16.0, 14.5],
                    "precipitation_probability_max": [10, 20, 0],
                    "weathercode": [0, 1, 0],
                },
            }
        elif name == "search_places":
            return {
                "places": [
                    {
                        "xid": "X_LOUVRE",
                        "name": "Louvre Museum",
                        "lat": 48.8606,
                        "lon": 2.3376,
                        "kinds": "museums",
                    }
                ]
            }
        elif name == "search_prices":
            return {
                "results": [
                    {
                        "url": "https://hotelparis.com/deal",
                        "content": "Double room rate is 100.00 USD per night for travelers.",
                    },
                    {
                        "url": "https://louvre.fr/tickets",
                        "content": "Louvre entry ticket is 20.00 USD per person.",
                    },
                ]
            }
        elif name == "get_exchange_rates":
            return {"base": args.get("base", "USD"), "rates": {"EUR": 0.92}}
        return {"error": f"Unknown tool {name}"}

    return mock_dispatch


def get_base_itinerary():
    return {
        "destination": "Paris",
        "currency": "USD",
        "days": [
            {
                "day": 1,
                "date": "2026-06-01",
                "activities": [
                    {
                        "slot": "morning",
                        "name": "Louvre Museum",
                        "xid": "X_LOUVRE",
                        "lat": 48.8606,
                        "lon": 2.3376,
                    }
                ],
                "items": [
                    {
                        "name": "Hotel Paris",
                        "category": "lodging",
                        "unit_price": 100.00,
                        "quantity": 1,
                        "unit_label": "night",
                        "per_traveler": False,
                        "currency": "USD",
                        "source": "web",
                        "evidence": {
                            "url": "https://hotelparis.com/deal",
                            "quote": "Double room rate is 100.00 USD per night",
                        },
                    },
                    {
                        "name": "Louvre Entry Ticket",
                        "category": "activity",
                        "unit_price": 20.00,
                        "quantity": 1,
                        "unit_label": "ticket",
                        "per_traveler": True,
                        "currency": "USD",
                        "source": "web",
                        "evidence": {
                            "url": "https://louvre.fr/tickets",
                            "quote": "Louvre entry ticket is 20.00 USD per person.",
                        },
                    },
                ],
            }
        ],
        "unpriced": [
            {
                "name": "Metro Tickets",
                "category": "transport",
                "reason": "Small cash tickets bought at station",
            }
        ],
    }


# ==================== TESTS ====================

def test_happy_path(sample_request):
    """Test standard happy path: tools are researched and valid itinerary is submitted within budget."""
    itinerary_data = get_base_itinerary()

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("get_weather", {"city": "Paris", "start_date": "2026-06-01", "end_date": "2026-06-03"}, "call_w")]),
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris", "interests": ["museums"]}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel Paris"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    event_types = [e["type"] for e in events]
    assert "tool_start" in event_types
    assert "tool_end" in event_types
    assert "final" in event_types
    assert "error" not in event_types
    assert "replan" not in event_types

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event["data"]["over_budget"] is False
    assert final_event["data"]["itinerary"].destination == "Paris"
    # Cost: 100 + (20 * 2 travelers) = 140 USD
    assert final_event["data"]["summary"].total == Decimal("140.00")
    assert final_event["data"]["summary"].verified_total == Decimal("140.00")
    # Weather was attached to day 1
    assert final_event["data"]["itinerary"].days[0].weather is not None
    assert final_event["data"]["itinerary"].days[0].weather["temp_max"] == 24.0


def test_over_budget_then_fixed(sample_request):
    """Test itinerary initially over budget triggers replan event, then succeeds when fixed."""
    sample_request.budget = Decimal("100.00")  # Budget: 100

    expensive_itinerary = get_base_itinerary()
    # Hotel 100 + Louvre (20 * 2) = 140 > 100

    cheaper_itinerary = copy.deepcopy(expensive_itinerary)
    # Remove hotel, keep only Louvre tickets = 40 <= 100
    cheaper_itinerary["days"][0]["items"] = [cheaper_itinerary["days"][0]["items"][1]]

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", expensive_itinerary, "call_sub1")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", cheaper_itinerary, "call_sub2")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, max_replans=2))

    event_types = [e["type"] for e in events]
    assert event_types.count("replan") == 1
    assert "final" in event_types

    replan_event = next(e for e in events if e["type"] == "replan")
    assert replan_event["data"]["replan_count"] == 1
    assert replan_event["data"]["over_by"] == Decimal("40.00")
    assert "revise and resubmit" in replan_event["data"]["instruction"]

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event["data"]["over_budget"] is False
    assert final_event["data"]["summary"].total == Decimal("40.00")


def test_still_over_after_max_replans_returns_over_budget_true(sample_request):
    """Test that exceeding MAX_REPLANS yields final with over_budget=True."""
    sample_request.budget = Decimal("50.00")  # Budget: 50
    expensive_itinerary = get_base_itinerary()  # Cost: 140

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        # First attempt -> replan 1
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", expensive_itinerary, "call_sub1")]),
        # Second attempt -> replan 2
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", expensive_itinerary, "call_sub2")]),
        # Third attempt -> max replans reached (2) -> final with over_budget=True
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", expensive_itinerary, "call_sub3")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, max_replans=2))

    replan_events = [e for e in events if e["type"] == "replan"]
    assert len(replan_events) == 2

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event["data"]["over_budget"] is True
    assert final_event["data"]["verdict"].within_budget is False


def test_invalid_schema_then_fixed(sample_request):
    """Test schema validation failure is returned to model as tool error, then fixed."""
    invalid_itinerary = {"destination": "Paris"}  # Missing days, currency, unpriced
    valid_itinerary = get_base_itinerary()

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", invalid_itinerary, "call_sub1")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", valid_itinerary, "call_sub2")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    tool_ends = [e for e in events if e["type"] == "tool_end" and e["data"]["name"] == "submit_itinerary"]
    assert len(tool_ends) == 2
    # First submit failed validation
    assert "error" in tool_ends[0]["data"]["result"]
    assert "validation failed" in tool_ends[0]["data"]["result"]["error"].lower()

    # Second submit succeeded
    final_event = next((e for e in events if e["type"] == "final"), None)
    assert final_event is not None
    assert final_event["data"]["over_budget"] is False


def test_fabricated_quote_rejected_then_fixed(sample_request):
    """Test that a fabricated quote not in search results is rejected, then succeeds when corrected."""
    fabricated_itinerary = get_base_itinerary()
    fabricated_itinerary["days"][0]["items"][0]["evidence"]["quote"] = "Invented quote text 100.00"

    valid_itinerary = get_base_itinerary()

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", fabricated_itinerary, "call_sub1")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", valid_itinerary, "call_sub2")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    tool_ends = [e for e in events if e["type"] == "tool_end" and e["data"]["name"] == "submit_itinerary"]
    assert len(tool_ends) == 2
    assert "verification failed" in tool_ends[0]["data"]["result"]["error"].lower()
    assert "quote was not found in content" in tool_ends[0]["data"]["result"]["error"].lower()

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event is not None


def test_unknown_xid_rejected(sample_request):
    """Test that an activity with unknown xid is rejected during verification."""
    bad_itinerary = get_base_itinerary()
    bad_itinerary["days"][0]["activities"][0]["xid"] = "X_UNKNOWN_999"

    valid_itinerary = get_base_itinerary()

    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", bad_itinerary, "call_sub1")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", valid_itinerary, "call_sub2")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    tool_ends = [e for e in events if e["type"] == "tool_end" and e["data"]["name"] == "submit_itinerary"]
    assert "x_unknown_999" in tool_ends[0]["data"]["result"]["error"].lower()


def test_llm_estimate_flag(sample_request):
    """Test llm_estimate items are rejected when ALLOW_LLM_ESTIMATES is False,
    and accepted/kept separate when True."""
    estimate_itinerary = get_base_itinerary()
    estimate_itinerary["days"][0]["items"].append({
        "name": "Estimated Dinner",
        "category": "food",
        "unit_price": 30.00,
        "quantity": 1,
        "unit_label": "meal",
        "per_traveler": True,
        "currency": "USD",
        "source": "llm_estimate",
        "evidence": None,
    })

    # Part A: Disallowed
    fake_llm_disallowed = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", estimate_itinerary, "call_sub")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm_disallowed, allow_llm_estimates=False, max_steps=4))

    tool_end = next(e for e in events if e["type"] == "tool_end" and e["data"]["name"] == "submit_itinerary")
    assert "error" in tool_end["data"]["result"]
    assert "llm estimates are not allowed" in tool_end["data"]["result"]["error"].lower()

    # Part B: Allowed
    fake_llm_allowed = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", estimate_itinerary, "call_sub")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm_allowed, allow_llm_estimates=True))

    final_event = next(e for e in events if e["type"] == "final")
    # Dinner: 30 * 2 travelers = 60
    assert final_event["data"]["summary"].estimated_total == Decimal("60.00")
    # Verified: Hotel 100 + Louvre (20 * 2) = 140
    assert final_event["data"]["summary"].verified_total == Decimal("140.00")
    assert final_event["data"]["summary"].total == Decimal("200.00")


def test_no_tool_call_then_nudged(sample_request):
    """Test reply with no tool call nudges the model to call submit_itinerary."""
    valid_itinerary = get_base_itinerary()

    fake_llm = ScriptedLLM([
        MockResponse(content="I am researching places for your Paris trip..."),
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "prices"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", valid_itinerary, "call_sub")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    assert len(fake_llm.calls) == 4
    # The second LLM call should have received the nudge in its messages
    second_call_messages = fake_llm.calls[1]["messages"]
    last_msg = second_call_messages[-1]
    assert last_msg["role"] == "user"
    assert "call submit_itinerary" in last_msg["content"]

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event is not None


def test_steps_exceeded(sample_request):
    """Test that exceeding MAX_STEPS yields an error event."""
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotels 1"}, "call_1")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotels 2"}, "call_2")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotels 3"}, "call_3")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, max_steps=3))

    event_types = [e["type"] for e in events]
    assert "error" in event_types
    assert "final" not in event_types

    error_event = next(e for e in events if e["type"] == "error")
    assert "maximum steps (3) exceeded" in error_event["data"]["message"].lower()


def test_final_messages_close_submit_tool_call(sample_request):
    """Test final messages append a tool response for submit_itinerary so /api/chat history stays valid."""
    itinerary_data = get_base_itinerary()
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel Paris"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub_final")]),
    ])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm))

    final_event = next(e for e in events if e["type"] == "final")
    msgs = final_event["data"]["messages"]
    assert msgs[-2]["role"] == "assistant"
    assert msgs[-2]["tool_calls"][0]["id"] == "call_sub_final"
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "call_sub_final"
    assert msgs[-1]["name"] == "submit_itinerary"


def make_sample_context():
    from app.agent.verification import RunContext
    ctx = RunContext()
    ctx.record_tool_result("search_places", make_mock_dispatch()("search_places", {"city": "Paris"}))
    ctx.record_tool_result("search_prices", make_mock_dispatch()("search_prices", {"query": "Paris"}))
    return ctx


def test_history_replay_keeps_signature_parts_unchanged_and_in_order(sample_request):
    """Requirement: history replay keeps signature parts unchanged and in order."""
    itinerary_data = get_base_itinerary()
    ctx = make_sample_context()

    # Create part with thought_signature
    sig_part = types.Part.from_function_call(name="get_weather", args={"city": "Paris"})
    sig_part.thought_signature = b"thought_signature_verified_bytes_12345"

    resp1 = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[sig_part]),
                finish_reason=types.FinishReason.STOP,
            )
        ]
    )
    resp2 = MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub")])

    fake_llm = ScriptedLLM([resp1, resp2])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, run_context=ctx))

    assert len(fake_llm.calls) == 2
    # Turn 2 must send raw_contents preserving thought_signature on model part
    call2_contents = fake_llm.calls[1]["contents"]
    assert len(call2_contents) == 3
    # 0: initial user prompt
    assert call2_contents[0].role == "user"
    # 1: model turn replay with thought_signature preserved exactly
    assert call2_contents[1].role == "model"
    assert len(call2_contents[1].parts) == 1
    assert call2_contents[1].parts[0].thought_signature == b"thought_signature_verified_bytes_12345"
    assert call2_contents[1].parts[0].function_call.name == "get_weather"
    # 2: user function response turn
    assert call2_contents[2].role == "user"
    assert call2_contents[2].parts[0].function_response.name == "get_weather"

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event is not None


def test_parallel_function_call_replay_order(sample_request):
    """Requirement: parallel function-call replay order: model Content with all calls, then one user Content with all responses in same order."""
    itinerary_data = get_base_itinerary()
    ctx = make_sample_context()

    part1 = types.Part.from_function_call(name="get_weather", args={"city": "Paris"})
    part2 = types.Part.from_function_call(name="search_places", args={"city": "Paris"})

    resp1 = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[part1, part2]),
                finish_reason=types.FinishReason.STOP,
            )
        ]
    )
    resp2 = MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub")])

    fake_llm = ScriptedLLM([resp1, resp2])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, run_context=ctx))

    assert len(fake_llm.calls) == 2
    call2_contents = fake_llm.calls[1]["contents"]
    assert len(call2_contents) == 3

    # Model turn contains both function calls in order
    model_turn = call2_contents[1]
    assert model_turn.role == "model"
    assert len(model_turn.parts) == 2
    assert model_turn.parts[0].function_call.name == "get_weather"
    assert model_turn.parts[1].function_call.name == "search_places"

    # User response turn contains both function responses in the same order
    user_turn = call2_contents[2]
    assert user_turn.role == "user"
    assert len(user_turn.parts) == 2
    assert user_turn.parts[0].function_response.name == "get_weather"
    assert user_turn.parts[1].function_response.name == "search_places"


def test_run_level_failover_primary_fails_restarts_on_fallback(sample_request, monkeypatch):
    """Requirement: primary fails so the whole run restarts on fallback with fresh history."""
    monkeypatch.setenv("LLM_MODEL", "gemini-primary-model")
    monkeypatch.setenv("FALLBACK_MODEL", "gemini-fallback-model")

    itinerary_data = get_base_itinerary()

    call_histories = []

    def mock_llm(contents=None, model=None, **kwargs):
        call_histories.append({"model": model, "contents": list(contents) if contents else []})
        if model == "gemini-primary-model":
            raise RuntimeError("Primary model quota exceeded")
        elif model == "gemini-fallback-model":
            # Fallback model runs normal research then submit
            if len(call_histories) == 2:
                return MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")])
            elif len(call_histories) == 3:
                return MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "Paris"}, "call_pr")])
            return MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub")])
        raise ValueError(f"Unexpected model: {model}")

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=mock_llm))

    # Verify primary failed on call 0 and fallback started on call 1
    assert len(call_histories) >= 2
    assert call_histories[0]["model"] == "gemini-primary-model"
    assert call_histories[1]["model"] == "gemini-fallback-model"

    # Fallback must start with a fresh history (only the 1 initial user content turn)
    assert len(call_histories[1]["contents"]) == 1

    event_types = [e["type"] for e in events]
    assert "replan" in event_types
    assert "final" in event_types

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event["data"]["model_used"] == "gemini-fallback-model"


def test_max_tokens_triggers_one_corrective_retry(sample_request):
    """Requirement: MAX_TOKENS triggers one corrective retry."""
    itinerary_data = get_base_itinerary()
    ctx = make_sample_context()

    # First turn truncated with MAX_TOKENS
    cut_off_resp = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text="Here is your itine...")],
                ),
                finish_reason=types.FinishReason.MAX_TOKENS,
            )
        ]
    )
    # Corrected turn submits successfully
    success_resp = MockResponse(tool_calls=[MockToolCall("submit_itinerary", itinerary_data, "call_sub")])

    fake_llm = ScriptedLLM([cut_off_resp, success_resp])

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=fake_llm, run_context=ctx))

    assert len(fake_llm.calls) == 2
    second_call_contents = fake_llm.calls[1]["contents"]
    # Verify corrective message was appended
    corrective_part = second_call_contents[-1].parts[0]
    assert "shorter: at most 6 items per day, names under 60 characters" in corrective_part.text

    final_event = next(e for e in events if e["type"] == "final")
    assert final_event is not None


def test_client_error_message_no_provider_details(sample_request, monkeypatch):
    """Requirement: client error message contains no provider details."""
    monkeypatch.setenv("LLM_MODEL", "gemini-primary-model")
    monkeypatch.setenv("FALLBACK_MODEL", "gemini-fallback-model")

    def mock_llm(contents=None, model=None, **kwargs):
        raise RuntimeError("Internal Google GenerativeLanguage 503 Provider Crash with detailed stack trace")

    events = list(run_agent(sample_request, llm_chat=mock_llm))

    assert len(events) == 2  # replan (for fallback restart), then error
    error_event = next(e for e in events if e["type"] == "error")
    msg = error_event["data"]["message"]

    assert "The AI service is busy or unavailable. Please retry." in msg
    assert "request_id:" in msg
    assert "google" not in msg.lower()
    assert "gemini" not in msg.lower()
    assert "crash" not in msg.lower()
    assert "stack trace" not in msg.lower()
    assert "generativelanguage" not in msg.lower()

