from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from app.agent.orchestrator import build_fact_pack, run_agent
from app.agent.verification import RunContext, verify_evidence
from app.llm.client import LLMResponse
from app.schemas.itinerary import Category, CostItem, Evidence
from app.schemas.trip_request import TripRequest
from app.services.cache import clear_cache
from app.services.trust import get_trusted_domains, is_host_trusted, normalize_host
from app.tools.prices import search_prices


@pytest.fixture(autouse=True)
def _clear_tool_cache():
    clear_cache()
    yield
    clear_cache()


def test_subdomain_accepted():
    assert is_host_trusted("https://us.trip.com/flights/bom-del", "flight") is True
    assert is_host_trusted("https://WWW.TRIP.COM:443/hotels", "lodging") is True
    assert normalize_host("https://www.us.trip.com:8443/path") == "us.trip.com"


def test_lookalikes_rejected():
    assert is_host_trusted("https://makemytrip.com.evil.net/flights", "flight") is False
    assert is_host_trusted("https://trrip.com/flights", "flight") is False
    assert is_host_trusted("https://notmakemytrip.com/flights", "flight") is False


def test_bharatfare_rejected_for_flights_in_verification():
    assert is_host_trusted("https://bharatfare.com/flights", "flight") is False
    quote = "Mumbai to Delhi flight ₹4,500"
    ctx = RunContext(
        origin_coords=(19.0760, 72.8777),
        destination_coords=(28.6139, 77.2090),
        usd_rates={"INR": Decimal("0.012")},
    )
    ctx.record_tool_result("search_prices", [{"url": "https://bharatfare.com/flights", "content": quote}])
    item = CostItem(
        name="Mumbai to Delhi Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("4500.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="INR",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(url="https://bharatfare.com/flights", quote=quote),
    )
    failures = verify_evidence(item, ctx)
    assert any("source host not on the trusted list" in f for f in failures)


def test_allowlisted_result_accepted():
    quote = "Flights from ₹4,299 round trip"
    ctx = RunContext(
        origin_coords=(19.0760, 72.8777),
        destination_coords=(28.6139, 77.2090),
        usd_rates={"INR": Decimal("0.012")},
    )
    ctx.record_tool_result("search_prices", [{"url": "https://us.trip.com/flights/bom-del", "content": quote}])
    item = CostItem(
        name="Mumbai to Delhi Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("4299.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="INR",
        source="web",
        price_basis="lowest_any_date",
        trip_type="round_trip",
        evidence=Evidence(url="https://us.trip.com/flights/bom-del", quote=quote),
    )
    assert verify_evidence(item, ctx) == []


def test_allowlist_applied_to_search_parameters_and_filters_untrusted(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    captured_payloads = []

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "results": [
            {"title": "Untrusted", "url": "https://bharatfare.com/deal", "content": "Flight ₹4,000"},
            {"title": "Lookalike", "url": "https://makemytrip.com.evil.net/deal", "content": "Flight ₹4,100"},
            {"title": "Trusted", "url": "https://us.trip.com/flights", "content": "Flight ₹4,500"},
        ]
    }

    def fake_request(method, url, **kwargs):
        captured_payloads.append(kwargs.get("json", {}))
        return mock_resp

    with patch("app.tools.prices._request_with_retry", side_effect=fake_request):
        results = search_prices("Mumbai to Delhi flight price", trusted_category="flight")

    assert len(captured_payloads) == 1
    assert captured_payloads[0]["include_domains"] == get_trusted_domains("flight")
    assert len(results) == 1
    assert results[0]["url"] == "https://us.trip.com/flights"


def test_fact_pack_only_contains_trusted_flight_and_lodging():
    req = TripRequest(
        origin="Mumbai",
        destination="Delhi",
        start_date=date.today() + timedelta(days=5),
        end_date=date.today() + timedelta(days=8),
        budget=Decimal("25000.00"),
        currency="INR",
        travelers=1,
        style="mid",
    )
    ctx = RunContext()
    price_results = [
        (
            "Mumbai to Delhi flight round trip price",
            [
                {"url": "https://bharatfare.com/cheap", "content": "Flight ₹3,000"},
                {"url": "https://makemytrip.com.evil.net/x", "content": "Flight ₹3,100"},
                {"url": "https://us.trip.com/bom-del", "content": "Flight ₹4,500"},
            ],
        ),
        (
            "mid hotel lodging in Delhi per night price",
            [
                {"url": "https://randomblog.example/hotels", "content": "Hotel ₹2,000"},
                {"url": "https://www.booking.com/hotel/in/delhi", "content": "Hotel ₹3,500"},
            ],
        ),
        (
            "daily food and meal cost in Delhi mid budget price",
            [
                {"url": "https://budgetyourtrip.com/india/delhi", "content": "Meals ₹800 per day"},
            ],
        ),
    ]
    fact_pack, _ = build_fact_pack(req, {}, {"places": []}, price_results, ctx)
    prices = fact_pack["prices"]
    hosts = [p["host"] for p in prices]
    assert "bharatfare.com" not in hosts
    assert "makemytrip.com.evil.net" not in hosts
    assert "randomblog.example" not in hosts
    assert "us.trip.com" in hosts
    assert "booking.com" in hosts
    assert "budgetyourtrip.com" in hosts

    by_host = {p["host"]: p for p in prices}
    assert by_host["us.trip.com"]["trusted"] is True
    assert by_host["booking.com"]["trusted"] is True
    assert by_host["budgetyourtrip.com"]["trusted"] is False


def test_env_override_works(monkeypatch):
    monkeypatch.setenv("TRUSTED_FLIGHT_DOMAINS", "customair.example, myairline.org")
    monkeypatch.setenv("TRUSTED_LODGING_DOMAINS", "customstay.example")

    assert get_trusted_domains("flight") == ["customair.example", "myairline.org"]
    assert get_trusted_domains("lodging") == ["customstay.example"]
    assert is_host_trusted("https://sub.customair.example/book", "flight") is True
    assert is_host_trusted("https://trip.com/flights", "flight") is False
    assert is_host_trusted("https://www.customstay.example/room", "lodging") is True


def test_ui_badge_logic_in_item_row():
    jsx_path = Path(__file__).resolve().parent.parent.parent / "frontend" / "src" / "components" / "ItemRow.jsx"
    src = jsx_path.read_text(encoding="utf-8")
    assert 'const isTrustedSource = isVerifiedWeb && Boolean(item.source_trusted);' in src
    assert '{isTrustedSource && <Badge variant="verified" label="Trusted source" />}' in src
    assert 'label="Source-cited"' not in src
