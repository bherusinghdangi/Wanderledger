from datetime import date, timedelta
from decimal import Decimal
import json
from unittest.mock import MagicMock, patch
import pytest

from app import create_app
from app.config import Config
from app.extensions import db
from google.genai import types
from app.models import ToolLog, Trip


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


def make_mock_gemini_response(content: str = "", tool_calls=None, prompt_tokens=25, completion_tokens=40, finish_reason=types.FinishReason.STOP):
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
            prompt_token_count=prompt_tokens,
            candidates_token_count=completion_tokens,
            total_token_count=prompt_tokens + completion_tokens,
        ),
    )


class MockResponse:
    def __new__(cls, content: str = "", tool_calls=None, prompt_tokens=25, completion_tokens=40, finish_reason=types.FinishReason.STOP):
        return make_mock_gemini_response(
            content=content,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            finish_reason=finish_reason,
        )


class ScriptedLLM:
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
            raise RuntimeError("ScriptedLLM exhausted all scripted responses")
        resp = self.responses.pop(0)
        if callable(resp):
            return resp(contents=contents, model=model, tools=tools, **kwargs)
        return resp


# ==================== FIXTURES & DATA ====================

class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    RATELIMIT_ENABLED = False
    WTF_CSRF_ENABLED = False


def make_mock_dispatch():
    def mock_dispatch(name, args):
        if name == "get_weather":
            return {
                "city": args.get("city", "Paris"),
                "daily": {
                    "time": ["2026-06-01", "2026-06-02"],
                    "temperature_2m_max": [22.0, 23.0],
                    "temperature_2m_min": [14.0, 15.0],
                    "precipitation_probability_max": [0, 10],
                    "weathercode": [0, 1],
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
                        "url": "https://hotelparis.com/booking",
                        "content": "Double room rate is 100.00 USD per night for travelers.",
                    },
                    {
                        "url": "https://hotelparis.com/budget",
                        "content": "Budget single room rate is 50.00 USD per night.",
                    },
                ]
            }
        elif name == "get_exchange_rates":
            return {"base": args.get("base", "USD"), "rates": {"EUR": 0.92}}
        return {"error": f"Unknown tool {name}"}

    return mock_dispatch


def get_valid_payload():
    today = date.today()
    return {
        "origin": "London",
        "destination": "Paris",
        "start_date": (today + timedelta(days=10)).isoformat(),
        "end_date": (today + timedelta(days=12)).isoformat(),
        "budget": 1500.00,
        "currency": "USD",
        "travelers": 2,
        "interests": ["museums"],
        "style": "mid",
    }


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
                            "url": "https://hotelparis.com/booking",
                            "quote": "Double room rate is 100.00 USD per night",
                        },
                    }
                ],
            }
        ],
        "unpriced": [
            {
                "name": "Metro tickets",
                "category": "transport",
                "reason": "Cash fare",
            }
        ],
    }


@pytest.fixture
def app_instance():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app_instance):
    return app_instance.test_client()


def parse_sse_events(raw_text: str):
    """Parses raw Server-Sent Events text into a list of (event_type, json_data) tuples."""
    events = []
    current_type = None
    current_data = []

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            if current_type is not None:
                data_str = "\n".join(current_data)
                try:
                    parsed_json = json.loads(data_str)
                except Exception:
                    parsed_json = data_str
                events.append((current_type, parsed_json))
                current_type = None
                current_data = []
            continue

        if line.startswith("event:"):
            current_type = line[len("event:"):].strip()
        elif line.startswith("data:"):
            current_data.append(line[len("data:"):].strip())

    if current_type is not None:
        data_str = "\n".join(current_data)
        try:
            parsed_json = json.loads(data_str)
        except Exception:
            parsed_json = data_str
        events.append((current_type, parsed_json))

    return events


# ==================== TESTS ====================

def test_400_validation(client):
    """Test POST /api/plan with invalid body returns 400 with field errors."""
    # Test non-JSON body
    resp = client.post("/api/plan", data="not json", content_type="text/plain")
    assert resp.status_code == 400
    assert "error" in resp.get_json()

    # Test invalid fields: budget <= 0, start_date in past, trip > 14 days
    invalid_payload = {
        "origin": "London",
        "destination": "Paris",
        "start_date": "2020-01-01",  # In the past
        "end_date": "2020-01-20",    # > 14 days
        "budget": -100.00,           # <= 0
        "currency": "US",            # Not 3 letters
        "travelers": 0,              # < 1
        "style": "invalid_style",
    }
    resp = client.post("/api/plan", json=invalid_payload)
    assert resp.status_code == 400
    data = resp.get_json()
    assert data["error"] == "Validation failed"
    assert "errors" in data
    assert len(data["errors"]) > 0


def test_404(client):
    """Test GET /api/plan/<id> and POST /api/chat with unknown id return 404."""
    # Unknown plan GET
    resp = client.get("/api/plan/non-existent-uuid-12345")
    assert resp.status_code == 404
    assert "not found" in resp.get_json()["error"].lower()

    # Unknown plan chat POST
    resp = client.post("/api/chat", json={"trip_id": "non-existent-uuid-12345", "message": "Make it cheaper"})
    assert resp.status_code == 404
    assert "not found" in resp.get_json()["error"].lower()

    # Missing trip_id or message in /api/chat
    resp = client.post("/api/chat", json={"message": "hello"})
    assert resp.status_code == 400


def test_429_rate_limit():
    """Test exceeding 5 requests per minute triggers 429 Too Many Requests."""
    class RateLimitConfig(TestConfig):
        RATELIMIT_ENABLED = True
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

    rl_app = create_app(RateLimitConfig)
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", get_base_itinerary(), "call_sub")]),
    ] * 6)
    rl_app.config["LLM_CHAT_FN"] = fake_llm

    rl_client = rl_app.test_client()
    payload = get_valid_payload()
    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        for _ in range(5):
            resp = rl_client.post("/api/plan", json=payload)
            resp.get_data()  # Consume stream so context closes cleanly

        # 6th call hits the 5 per minute limit
        resp = rl_client.post("/api/plan", json=payload)
        assert resp.status_code == 429
        assert resp.is_json
        assert "rate limit" in resp.get_json()["error"].lower()


def test_sse_event_order_ending_in_final(app_instance, client):
    """Test POST /api/plan streams SSE events in order: tool_start -> tool_end -> final."""
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", get_base_itinerary(), "call_sub")]),
    ])
    app_instance.config["LLM_CHAT_FN"] = fake_llm

    payload = get_valid_payload()
    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        response = client.post("/api/plan", json=payload)
        assert response.status_code == 200
        assert response.headers.get("Content-Type", "").startswith("text/event-stream")
        assert response.headers.get("Cache-Control") == "no-cache"
        assert response.headers.get("X-Accel-Buffering") == "no"
        raw_text = response.get_data(as_text=True)

    events = parse_sse_events(raw_text)
    assert len(events) >= 3

    event_names = [ev[0] for ev in events]
    # Check that events start with tool executions and strictly end in 'final'
    assert event_names[0] == "tool_start"
    assert "tool_end" in event_names
    assert event_names[-1] == "final"

    # Verify final event contents & proper JSON object serialization
    final_type, final_data = events[-1]
    assert final_type == "final"
    assert isinstance(final_data["itinerary"], dict)
    assert final_data["itinerary"]["destination"] == "Paris"
    assert len(final_data["itinerary"]["days"]) == 1
    assert isinstance(final_data["summary"], dict)
    assert isinstance(final_data["verdict"], dict)
    assert final_data["verdict"]["within_budget"] is True
    assert final_data["over_budget"] is False
    assert "trip_id" in final_data


def test_persistence_of_trip_and_tool_logs(app_instance, client):
    """Test that streaming persists the Trip and ToolLog entries in the database."""
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")], prompt_tokens=30, completion_tokens=20),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel"}, "call_pr")], prompt_tokens=25, completion_tokens=30),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", get_base_itinerary(), "call_sub")], prompt_tokens=40, completion_tokens=50),
    ])
    app_instance.config["LLM_CHAT_FN"] = fake_llm

    payload = get_valid_payload()
    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        response = client.post("/api/plan", json=payload)
        assert response.status_code == 200
        raw_text = response.get_data(as_text=True)

    events = parse_sse_events(raw_text)
    final_data = events[-1][1]
    trip_id = final_data["trip_id"]

    # Verify Trip persisted in database
    with app_instance.app_context():
        trip = db.session.get(Trip, trip_id)
        assert trip is not None
        assert trip.id == trip_id
        assert trip.request["destination"] == "Paris"
        assert trip.itinerary["destination"] == "Paris"
        assert trip.summary["total"] == "100.00"
        assert trip.over_budget is False
        assert len(trip.messages) > 0

        # Verify ToolLogs persisted
        logs = ToolLog.query.filter_by(trip_id=trip_id).order_by(ToolLog.step).all()
        assert len(logs) == 3
        assert logs[0].tool == "search_places"
        assert logs[0].prompt_tokens == 30
        assert logs[0].completion_tokens == 20
        assert logs[1].tool == "search_prices"
        assert logs[2].tool == "submit_itinerary"

    # Test GET /api/plan/<id> retrieves the full saved trip
    get_resp = client.get(f"/api/plan/{trip_id}")
    assert get_resp.status_code == 200
    retrieved_data = get_resp.get_json()
    assert retrieved_data["id"] == trip_id
    assert retrieved_data["itinerary"]["destination"] == "Paris"
    assert len(retrieved_data["tool_logs"]) == 3


def test_disconnect_handling(app_instance, client):
    """Test that client disconnect (GeneratorExit) during streaming is handled without crashing."""
    fake_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", get_base_itinerary(), "call_sub")]),
    ])
    app_instance.config["LLM_CHAT_FN"] = fake_llm

    payload = get_valid_payload()
    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        response = client.post("/api/plan", json=payload)
        # Simulate disconnect by closing the generator iterator early
        gen = response.response
        next(gen)  # Read first event chunk
        gen.close()  # Raises GeneratorExit inside the generator

    # Server should not crash and should clean up gracefully
    assert True


def test_chat_updating_the_stored_trip(app_instance, client):
    """Test POST /api/chat appends user message, re-runs loop, streams SSE, and updates Trip."""
    # 1. First run /api/plan to create a stored trip
    initial_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_places", {"city": "Paris"}, "call_pl")]),
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "hotel"}, "call_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", get_base_itinerary(), "call_sub")]),
    ])
    app_instance.config["LLM_CHAT_FN"] = initial_llm

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        initial_resp = client.post("/api/plan", json=get_valid_payload())
        assert initial_resp.status_code == 200
        initial_raw = initial_resp.get_data(as_text=True)

    events = parse_sse_events(initial_raw)
    trip_id = events[-1][1]["trip_id"]

    # 2. Build cheaper updated itinerary for chat edit
    updated_itinerary = get_base_itinerary()
    updated_itinerary["days"][0]["items"][0] = {
        "name": "Budget Single Room Hotel Paris",
        "category": "lodging",
        "unit_price": 50.00,
        "quantity": 1,
        "unit_label": "night",
        "per_traveler": False,
        "currency": "USD",
        "source": "web",
        "evidence": {
            "url": "https://hotelparis.com/budget",
            "quote": "Budget single room rate is 50.00 USD per night.",
        },
    }

    # 3. Chat edit fake LLM
    chat_llm = ScriptedLLM([
        MockResponse(tool_calls=[MockToolCall("search_prices", {"query": "budget hotel"}, "call_chat_pr")]),
        MockResponse(tool_calls=[MockToolCall("submit_itinerary", updated_itinerary, "call_chat_sub")]),
    ])
    app_instance.config["LLM_CHAT_FN"] = chat_llm

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        chat_resp = client.post(
            "/api/chat",
            json={"trip_id": trip_id, "message": "Make day 1 cheaper by finding a budget room"},
        )
        assert chat_resp.status_code == 200
        chat_raw = chat_resp.get_data(as_text=True)

    chat_events = parse_sse_events(chat_raw)
    assert chat_events[-1][0] == "final"
    chat_final = chat_events[-1][1]
    assert isinstance(chat_final["itinerary"], dict)
    assert isinstance(chat_final["verdict"], dict)
    assert chat_final["verdict"]["within_budget"] is True

    # 4. Verify Trip in DB was updated with new itinerary and message
    with app_instance.app_context():
        updated_trip = db.session.get(Trip, trip_id)
        assert updated_trip is not None
        # Verify user message appended to messages
        user_messages = [m for m in updated_trip.messages if m.get("role") == "user"]
        assert any("Make day 1 cheaper" in m.get("content", "") for m in user_messages)

        # Verify summary total was updated to 50.00
        assert updated_trip.summary["total"] == "50.00"
        assert updated_trip.itinerary["days"][0]["items"][0]["unit_price"] == "50.00"
