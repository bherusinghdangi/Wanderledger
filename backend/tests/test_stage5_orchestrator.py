import copy
from datetime import date, timedelta
from decimal import Decimal
import json
import time
from unittest.mock import MagicMock, patch
import pytest

from google.genai import types
from app.config import Config
from app.schemas.trip_request import TripRequest
from app.schemas.itinerary import (
    Category,
    CostItem,
    Day,
    Evidence,
    Itinerary,
    Unpriced,
)
from app.agent.verification import RunContext, verify_evidence
from app.agent.orchestrator import (
    build_research_queries,
    build_fact_pack,
    map_source_ids_to_urls,
    run_agent,
)
from app.llm.client import TokenGovernor, LLMResponse, execute_chain_call, governor


# ==================== HELPERS & FIXTURES ====================

@pytest.fixture(autouse=True)
def reset_governor():
    governor.reset()
    yield
    governor.reset()

@pytest.fixture
def sample_request():
    return TripRequest(
        origin="London",
        destination="Paris",
        start_date=date.today() + timedelta(days=5),
        end_date=date.today() + timedelta(days=8),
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
                    "time": ["2026-06-01", "2026-06-02"],
                    "temperature_2m_max": [24.0, 25.0],
                    "temperature_2m_min": [15.0, 16.0],
                    "precipitation_probability_max": [10, 20],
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
                        "url": "https://www.booking.com/deal",
                        "content": "Double room rate is 100.00 USD per night for travelers. Or luxury suite 300.00 USD per night.",
                    },
                    {
                        "url": "https://us.trip.com/paris",
                        "content": "Flights round trip London to Paris 200.00 USD per person.",
                    },
                ]
            }
        elif name == "get_exchange_rates":
            return {"base": args.get("base", "USD"), "rates": {"EUR": 0.92}}
        return {"error": f"Unknown tool {name}"}

    return mock_dispatch


def get_base_itinerary_dict(sample_request, source_id="r1"):
    return {
        "destination": sample_request.destination,
        "currency": "USD",
        "days": [
            {
                "day": 1,
                "date": sample_request.start_date.isoformat(),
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
                        "quantity": 3,
                        "unit_label": "night",
                        "per_traveler": False,
                        "currency": "USD",
                        "source": "web",
                        "source_id": source_id,
                        "evidence": {
                            "quote": "Double room rate is 100.00 USD per night",
                        },
                    }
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


# ==================== 12 REQUIRED TESTS ====================

def test_research_queries_built_from_request_including_trip_type():
    """1. Research queries built in code from request: flights (respecting trip_type), lodging, food, transport, attractions. At most 5 queries."""
    req_rt = TripRequest(
        origin="Bengaluru",
        destination="Paris",
        start_date=date.today() + timedelta(days=5),
        end_date=date.today() + timedelta(days=10),
        budget=Decimal("2000.00"),
        currency="USD",
        travelers=2,
        trip_type="round_trip",
        style="budget",
    )
    queries_rt = build_research_queries(req_rt)
    assert len(queries_rt) <= 5
    assert any("round trip" in q.lower() and "bengaluru" in q.lower() and "paris" in q.lower() for q in queries_rt)
    assert any("budget lodging" in q.lower() or "hotel" in q.lower() for q in queries_rt)
    assert any("food" in q.lower() or "dining" in q.lower() for q in queries_rt)

    req_ow = TripRequest(
        origin="Mumbai",
        destination="London",
        start_date=date.today() + timedelta(days=5),
        end_date=date.today() + timedelta(days=10),
        budget=Decimal("2000.00"),
        currency="USD",
        travelers=1,
        trip_type="one_way",
        style="luxury",
    )
    queries_ow = build_research_queries(req_ow)
    assert any("one way" in q.lower() and "mumbai" in q.lower() and "london" in q.lower() for q in queries_ow)
    assert any("luxury" in q.lower() for q in queries_ow)


def test_fact_pack_stays_under_groq_max_input_tokens(sample_request):
    """2. Fact pack stays under GROQ_MAX_INPUT_TOKENS (default 4000, estimated tokens as len/4)."""
    ctx = RunContext()
    weather_res = {
        "city": "Paris",
        "daily": {
            "time": ["2026-06-01", "2026-06-02", "2026-06-03"],
            "temperature_2m_max": [25.0, 26.0, 24.0],
            "temperature_2m_min": [15.0, 16.0, 14.0],
            "precipitation_probability_max": [0, 10, 20],
        },
    }
    # Large number of places
    places_res = {
        "places": [
            {"xid": f"X_{i}", "name": f"Sightseeing Place {i}", "kinds": "museums,historic,architecture"}
            for i in range(50)
        ]
    }
    # Large number of price search results
    price_results = [
        (f"query_{i}", {
            "results": [
                {"url": f"https://example.com/{i}/{j}", "content": "Price is 50.00 USD " * 20}
                for j in range(10)
            ]
        })
        for i in range(5)
    ]

    fact_pack, fact_pack_json = build_fact_pack(
        req=sample_request,
        weather_res=weather_res,
        places_res=places_res,
        price_results=price_results,
        ctx=ctx,
        max_input_tokens=4000,
    )
    estimated_tokens = len(fact_pack_json) // 4
    assert estimated_tokens <= 4000
    assert len(fact_pack.get("places", [])) <= 12
    for pr in fact_pack.get("prices", []):
        assert len(pr.get("content", "")) <= 300


def test_source_id_maps_to_the_right_url(sample_request):
    """3. Model cites results by id (e.g. 'r1'); code maps id to URL; ctx.source_map has matching mapping."""
    ctx = RunContext()
    ctx.source_map["r1"] = "https://www.booking.com/deal"
    ctx.web_results["https://www.booking.com/deal"] = "Double room rate is 100.00 USD per night for travelers."

    raw_itinerary = get_base_itinerary_dict(sample_request, source_id="r1")
    mapped = map_source_ids_to_urls(raw_itinerary, ctx)

    item = mapped["days"][0]["items"][0]
    assert item["evidence"]["url"] == "https://www.booking.com/deal"


def test_quote_must_match_stored_truncated_content():
    """4. Verification compares the quote to that same stored truncated content."""
    ctx = RunContext()
    real_url = "https://www.booking.com/price"
    ctx.source_map["r1"] = real_url
    stored_trunc = "Standard room rate is $150 per night."
    ctx.web_results[real_url] = stored_trunc

    item_valid = CostItem(
        name="Hotel Room",
        category=Category.LODGING,
        unit_price=Decimal("150.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=False,
        currency="USD",
        source="web",
        evidence=Evidence(url=real_url, quote="rate is $150 per night"),
    )
    errs_valid = verify_evidence(item_valid, ctx)
    assert errs_valid == []

    item_invalid = CostItem(
        name="Hotel Room",
        category=Category.LODGING,
        unit_price=Decimal("150.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=False,
        currency="USD",
        source="web",
        evidence=Evidence(url=real_url, quote="Fabricated quote not in stored text"),
    )
    errs_invalid = verify_evidence(item_invalid, ctx)
    assert any("evidence quote was not found in content" in e for e in errs_invalid)


def test_at_most_3_llm_calls_per_run(sample_request):
    """5. MAX_LLM_CALLS=3 per run. After limit, returns best plan or error; never calls LLM > 3 times."""
    call_count = 0

    def mock_llm_always_fails(**kwargs):
        nonlocal call_count
        call_count += 1
        # Returns invalid schema to trigger repair
        return LLMResponse(provider="mock", model="mock", tool_args={"invalid": "no_days"})

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=mock_llm_always_fails))

    assert call_count <= 3
    # Ended with error event since no verified plan could be produced
    event_types = [e["type"] for e in events]
    assert "error" in event_types


def test_repair_triggered_after_validation_failure(sample_request):
    """6. REPAIR: on validation failure, make ONE repair call with compact errors and previous output."""
    call_args_received = []

    def mock_llm_repair(**kwargs):
        call_args_received.append(kwargs)
        if len(call_args_received) == 1:
            # First call returns invalid xid to trigger validation failure
            bad_data = get_base_itinerary_dict(sample_request, source_id="r1")
            bad_data["days"][0]["activities"][0]["xid"] = "UNKNOWN_XID"
            return LLMResponse(provider="mock", model="mock", tool_args=bad_data)
        else:
            # Second call fixes xid
            good_data = get_base_itinerary_dict(sample_request, source_id="r1")
            return LLMResponse(provider="mock", model="mock", tool_args=good_data)

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=mock_llm_repair))

    assert len(call_args_received) == 2
    # Verify the prompt for call 2 contains compact errors
    repair_prompt = call_args_received[1].get("prompt", "")
    assert "validation errors" in repair_prompt.lower()
    assert "UNKNOWN_XID" in repair_prompt

    event_types = [e["type"] for e in events]
    assert "final" in event_types


def test_revision_after_over_budget_returns_cheapest_verified_plan(sample_request):
    """7. OVER BUDGET: if over_by > 0, run up to 2 extra searches for cheaper options, then ONE revision call. Keep cheapest plan."""
    sample_request.budget = Decimal("150.00")  # Strict budget
    call_args_received = []

    expensive_plan = get_base_itinerary_dict(sample_request, source_id="r1")
    expensive_plan["days"][0]["items"][0]["quantity"] = 1
    expensive_plan["days"][0]["items"][0]["unit_price"] = 300.00
    expensive_plan["days"][0]["items"][0]["evidence"]["quote"] = "luxury suite 300.00 USD per night."

    cheaper_plan = copy.deepcopy(expensive_plan)
    cheaper_plan["days"][0]["items"][0]["unit_price"] = 100.00
    cheaper_plan["days"][0]["items"][0]["evidence"]["quote"] = "Double room rate is 100.00 USD per night"

    def mock_llm_revision(**kwargs):
        call_args_received.append(kwargs)
        if len(call_args_received) == 1:
            return LLMResponse(provider="mock", model="mock", tool_args=expensive_plan)
        else:
            return LLMResponse(provider="mock", model="mock", tool_args=cheaper_plan)

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=mock_llm_revision))

    assert len(call_args_received) == 2
    revision_prompt = call_args_received[1].get("prompt", "")
    assert "over budget" in revision_prompt.lower()

    final_event = [e for e in events if e["type"] == "final"][0]
    assert final_event["data"]["over_budget"] is False
    assert Decimal(str(final_event["data"]["summary"]["total"])) == Decimal("100.00")


def test_token_governor_switches_model_instead_of_waiting_when_tpm_limit_exceeded():
    """8. Before each call, if estimated input + max output + used in window > 85% of limit, use next chain entry."""
    gov = TokenGovernor()
    provider = "groq"
    model = "openai/gpt-oss-120b"
    limit = 8000  # GROQ_TPM_LIMIT

    # Currently 0 tokens used
    assert gov.can_call(provider, model, estimated_input=2000, max_output=2500, limit=limit) is True

    # Record 4000 tokens used in window
    gov.record_usage(provider, model, 4000)

    # 4000 used + 2000 input + 2500 max_output = 8500 > 85% of 8000 (6800) -> should be False!
    assert gov.can_call(provider, model, estimated_input=2000, max_output=2500, limit=limit) is False


def test_413_and_404_trigger_per_call_failover():
    """9. Per-call failover is allowed on 413, 404, or unrecoverable error."""
    call_history = []

    def fake_groq(model, *args, **kwargs):
        call_history.append(model)
        if model == "openai/gpt-oss-120b":
            raise RuntimeError("413 Request too large for model")
        elif model == "openai/gpt-oss-20b":
            raise RuntimeError("404 Model not found")
        else:
            return LLMResponse(provider="groq", model=model, tool_args={"success": True})

    with patch("app.llm.client.call_groq_single", side_effect=fake_groq), \
         patch("app.llm.client.Config.LLM_CHAIN", [
             ("groq", "openai/gpt-oss-120b"),
             ("groq", "openai/gpt-oss-20b"),
             ("groq", "qwen/qwen3.8-27b"),
         ]):
        resp, failover_occurred, call_records = execute_chain_call(
            system_instruction="sys",
            prompt="prompt",
        )

    assert failover_occurred is True
    assert call_history == ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    assert resp.model == "qwen/qwen3.8-27b"


def test_parse_failure_retries_once_with_shorter_then_fails_over():
    """10. Tool-call parse failure after ONE corrective retry ('shorter'), then fails over."""
    attempts = []

    def fake_groq(model, messages=None, *args, **kwargs):
        last_prompt = messages[-1]["content"] if messages else ""
        attempts.append((model, last_prompt))
        if model == "openai/gpt-oss-120b":
            # Return invalid tool arguments
            return LLMResponse(provider="groq", model=model, tool_args=None, content="Broken JSON")
        return LLMResponse(provider="groq", model=model, tool_args={"valid": True})

    with patch("app.llm.client.call_groq_single", side_effect=fake_groq), \
         patch("app.llm.client.Config.LLM_CHAIN", [
             ("groq", "openai/gpt-oss-120b"),
             ("groq", "openai/gpt-oss-20b"),
         ]):
        resp, failover_occurred, call_records = execute_chain_call(
            system_instruction="sys",
            prompt="Initial prompt",
        )

    # 120b attempted initially, then corrective retry ("shorter"), then failover to 20b
    assert len(attempts) == 3
    assert attempts[0][0] == "openai/gpt-oss-120b"
    assert attempts[1][0] == "openai/gpt-oss-120b"
    assert "shorter" in attempts[1][1]
    assert attempts[2][0] == "openai/gpt-oss-20b"
    assert resp.model == "openai/gpt-oss-20b"


def test_fallback_call_is_stateless():
    """11. Fallback call is stateless: because each call is stateless, no conversation history is replayed."""
    recorded_prompts = []

    def fake_call(model, messages=None, *args, **kwargs):
        last_prompt = messages[-1]["content"] if messages else ""
        recorded_prompts.append((model, last_prompt))
        if model == "openai/gpt-oss-120b":
            raise RuntimeError("500 Server error")
        return LLMResponse(provider="groq", model=model, tool_args={"done": True})

    with patch("app.llm.client.call_groq_single", side_effect=fake_call), \
         patch("time.sleep", return_value=None), \
         patch("app.llm.client.Config.LLM_CHAIN", [
             ("groq", "openai/gpt-oss-120b"),
             ("groq", "openai/gpt-oss-20b"),
         ]):
        execute_chain_call(
            system_instruction="sys",
            prompt="Clean Stateless Fact Pack Prompt",
        )

    # 120b retries 500 server error twice (3 calls), then fails over to 20b (1 call) = 4 calls total
    assert len(recorded_prompts) == 4
    assert recorded_prompts[-1][0] == "openai/gpt-oss-20b"
    # Verify every call received identical prompt without any replayed history
    assert all(prompt == "Clean Stateless Fact Pack Prompt" for _, prompt in recorded_prompts)


def test_plan_json_contract_is_unchanged(sample_request):
    """12. Plan JSON contract is unchanged: destination, currency, days, unpriced, summary, verdict, served_by."""
    valid_plan = get_base_itinerary_dict(sample_request, source_id="r1")

    def mock_llm_success(**kwargs):
        return LLMResponse(provider="groq", model="openai/gpt-oss-120b", tool_args=valid_plan)

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()):
        events = list(run_agent(sample_request, llm_chat=mock_llm_success))

    final_events = [e for e in events if e["type"] == "final"]
    assert len(final_events) == 1
    final_data = final_events[0]["data"]

    # Check root keys
    assert "itinerary" in final_data
    assert "summary" in final_data
    assert "verdict" in final_data
    assert "over_budget" in final_data
    assert "served_by" in final_data

    # Check itinerary structure
    itin = final_data["itinerary"]
    assert hasattr(itin, "destination") or "destination" in itin
    assert hasattr(itin, "days") or "days" in itin
    assert hasattr(itin, "unpriced") or "unpriced" in itin

    # Check summary structure (including honest pricing fields)
    summ = final_data["summary"]
    assert "total" in summ
    assert "date_specific_total" in summ
    assert "indicative_total" in summ

    # Check served_by metadata
    sb = final_data["served_by"]
    assert "provider" in sb
    assert "model" in sb
    assert "failover" in sb
    assert "calls" in sb


def test_missing_coordinates_sets_flight_unpriced_plausibility_not_checked(sample_request):
    """Missing coordinates must NOT guess: flight is moved to unpriced with 'plausibility not checked'."""
    plan = get_base_itinerary_dict(sample_request, source_id="r1")
    plan["days"][0]["items"].append({
        "name": "London to Paris Flight",
        "category": "flight",
        "unit_price": 200.00,
        "quantity": 1,
        "unit_label": "flight",
        "per_traveler": True,
        "currency": "USD",
        "source": "web",
        "source_id": "r2",
        "price_basis": "lowest_any_date",
        "trip_type": "round_trip",
        "evidence": {"quote": "Flights round trip London to Paris 200.00 USD per person."},
    })

    def mock_llm(**kwargs):
        return LLMResponse(provider="groq", model="openai/gpt-oss-120b", tool_args=plan)

    with patch("app.agent.orchestrator.dispatch", side_effect=make_mock_dispatch()), \
         patch("app.agent.orchestrator.geocode_city", return_value=None):
        events = list(run_agent(sample_request, llm_chat=mock_llm))

    final_data = [e["data"] for e in events if e["type"] == "final"][0]
    unpriced = final_data["itinerary"].unpriced
    assert any(u.name == "London to Paris Flight" and u.reason == "plausibility not checked" for u in unpriced)


def test_final_attempt_demotes_rejected_item_to_unpriced_with_reason(sample_request):
    """After final attempt, still-rejected items become unpriced with their specific rejection reason."""
    bad_plan = get_base_itinerary_dict(sample_request, source_id="r1")
    bad_plan["days"][0]["items"] = [{
        "name": "Bogus Discount Flight",
        "category": "flight",
        "unit_price": 75.00,
        "quantity": 1,
        "unit_label": "flight",
        "per_traveler": False,
        "currency": "USD",
        "source": "web",
        "source_id": "r2",
        "price_basis": "lowest_any_date",
        "evidence": {"quote": "Save $75 on flights today"},
    }]

    def mock_dispatch_with_discount(name, args):
        if name == "get_weather":
            w = make_mock_dispatch()(name, args)
            w["latitude"] = 48.8534
            w["longitude"] = 2.3488
            return w
        if name == "search_prices":
            return {
                "results": [
                    {"url": "https://www.booking.com/deal", "content": "Double room rate is 100.00 USD per night."},
                    {"url": "https://us.trip.com/paris", "content": "Save $75 on flights today"},
                ]
            }
        return make_mock_dispatch()(name, args)

    def mock_llm_always_bad(**kwargs):
        return LLMResponse(provider="groq", model="openai/gpt-oss-120b", tool_args=copy.deepcopy(bad_plan))

    with patch("app.agent.orchestrator.dispatch", side_effect=mock_dispatch_with_discount), \
         patch("app.agent.orchestrator.geocode_city", return_value=(51.5074, -0.1278)), \
         patch("app.config.Config.MAX_LLM_CALLS", 2):
        events = list(run_agent(sample_request, llm_chat=mock_llm_always_bad))

    final_events = [e for e in events if e["type"] == "final"]
    assert len(final_events) == 1
    unpriced = final_events[0]["data"]["itinerary"].unpriced
    assert any(
        u.name == "Bogus Discount Flight" and "the number appears as a fee or discount, not a fare" in u.reason
        for u in unpriced
    )
