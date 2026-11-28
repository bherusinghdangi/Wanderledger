from unittest.mock import MagicMock, patch
import httpx
import pytest
from app.agent.tool_registry import TOOL_SCHEMAS, dispatch
from app.services.cache import clear_cache
from app.tools.currency import get_exchange_rates, get_rates
from app.tools.places import search_places
from app.tools.prices import search_prices
from app.tools.weather import get_weather
from app.schemas.itinerary import CostItem, Day, Itinerary, Category


@pytest.fixture(autouse=True)
def clean_cache():
    """Ensure clean cache before and after every test."""
    clear_cache()
    yield
    clear_cache()


# ==================== WEATHER TOOL TESTS ====================

def test_weather_success():
    def mock_request(method, url, **kwargs):
        if "geocoding-api" in url:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": [{"latitude": 48.85, "longitude": 2.35}]}
            return mock_resp
        elif "api.open-meteo" in url:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "daily": {
                    "time": ["2026-06-01"],
                    "temperature_2m_max": [24.5],
                    "temperature_2m_min": [14.2],
                }
            }
            return mock_resp
        raise ValueError(f"Unexpected url {url}")

    with patch("httpx.Client.request", side_effect=mock_request):
        res = get_weather("Paris", "2026-06-01", "2026-06-02")
        assert "error" not in res
        assert res["city"] == "Paris"
        assert "daily" in res
        assert res["daily"]["temperature_2m_max"] == [24.5]


def test_weather_timeout():
    with patch("httpx.Client.request", side_effect=httpx.TimeoutException("Connection timed out")):
        res = get_weather("Paris", "2026-06-01", "2026-06-02")
        assert "error" in res
        assert "timed out" in res["error"]


def test_weather_missing_input():
    res = get_weather("", "2026-06-01", "2026-06-02")
    assert "error" in res
    assert "required" in res["error"].lower()


def test_weather_api_error_outside_horizon():
    def mock_request(method, url, **kwargs):
        if "geocoding-api" in url:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": [{"latitude": 48.85, "longitude": 2.35}]}
            return mock_resp
        elif "api.open-meteo" in url:
            # 400 returned when date is beyond forecast horizon
            mock_resp = MagicMock()
            mock_resp.status_code = 400
            mock_resp.json.return_value = {"error": True, "reason": "Date out of range"}
            return mock_resp

    with patch("httpx.Client.request", side_effect=mock_request):
        res = get_weather("Paris", "2027-01-01", "2027-01-05")
        assert res == {"error": "no forecast available for these dates"}


def test_weather_cache_hit():
    mock_resp_geo = MagicMock()
    mock_resp_geo.status_code = 200
    mock_resp_geo.json.return_value = {"results": [{"latitude": 48.85, "longitude": 2.35}]}

    mock_resp_forecast = MagicMock()
    mock_resp_forecast.status_code = 200
    mock_resp_forecast.json.return_value = {"daily": {"temp": [20]}}

    with patch("httpx.Client.request", side_effect=[mock_resp_geo, mock_resp_forecast]) as mock_call:
        res1 = get_weather("Berlin", "2026-07-01", "2026-07-02")
        assert "error" not in res1
        assert mock_call.call_count == 2

        # Second identical call must be served from cachetools TTLCache
        res2 = get_weather("Berlin", "2026-07-01", "2026-07-02")
        assert res2 == res1
        assert mock_call.call_count == 2  # No new network calls made!


# ==================== PLACES TOOL TESTS ====================

def test_places_success(monkeypatch):
    monkeypatch.setenv("OPENTRIPMAP_API_KEY", "test-key-123")

    def mock_request(method, url, **kwargs):
        if "geoname" in url:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"lat": 35.68, "lon": 139.76}
            return mock_resp
        elif "radius" in url:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = [
                {
                    "xid": "X100",
                    "name": "Tokyo Tower",
                    "point": {"lat": 35.658, "lon": 139.745},
                    "kinds": "architecture,interesting_places",
                },
                {
                    "xid": "X101",
                    "name": "",  # Unnamed place should be filtered out
                    "point": {"lat": 35.6, "lon": 139.7},
                },
            ]
            return mock_resp

    with patch("httpx.Client.request", side_effect=mock_request):
        res = search_places("Tokyo", interests=["architecture"])
        assert "error" not in res
        assert "places" in res
        assert len(res["places"]) == 1
        place = res["places"][0]
        assert place["name"] == "Tokyo Tower"
        assert place["xid"] == "X100"
        assert "kinds" in place
        assert "price" not in place  # No prices per spec


def test_places_missing_key(monkeypatch):
    monkeypatch.setenv("OPENTRIPMAP_API_KEY", "")
    res = search_places("Rome")
    assert res == {"error": "Missing OPENTRIPMAP_API_KEY"}


def test_places_timeout(monkeypatch):
    monkeypatch.setenv("OPENTRIPMAP_API_KEY", "test-key")
    with patch("httpx.Client.request", side_effect=httpx.TimeoutException("Timeout")):
        res = search_places("Rome")
        assert "error" in res
        assert "timed out" in res["error"]


def test_places_api_error(monkeypatch):
    monkeypatch.setenv("OPENTRIPMAP_API_KEY", "test-key")
    mock_resp = MagicMock()
    mock_resp.status_code = 401
    with patch("httpx.Client.request", return_value=mock_resp):
        res = search_places("Rome")
        assert res == {"error": "Invalid OPENTRIPMAP_API_KEY"}


def test_places_cache_hit(monkeypatch):
    monkeypatch.setenv("OPENTRIPMAP_API_KEY", "test-key")
    mock_geo = MagicMock(status_code=200)
    mock_geo.json.return_value = {"lat": 41.9, "lon": 12.5}
    mock_radius = MagicMock(status_code=200)
    mock_radius.json.return_value = [{"xid": "P1", "name": "Colosseum", "point": {"lat": 41.89, "lon": 12.49}}]

    with patch("httpx.Client.request", side_effect=[mock_geo, mock_radius]) as mock_call:
        res1 = search_places("Rome")
        assert len(res1["places"]) == 1
        assert mock_call.call_count == 2

        # Second call cached
        res2 = search_places("Rome")
        assert res2 == res1
        assert mock_call.call_count == 2


# ==================== CURRENCY TOOL TESTS ====================

def test_currency_success():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "amount": 1.0,
        "base": "USD",
        "date": "2026-05-10",
        "rates": {"EUR": 0.92, "GBP": 0.79},
    }
    with patch("httpx.Client.request", return_value=mock_resp):
        res = get_exchange_rates("USD", "EUR,GBP")
        assert "error" not in res
        assert res["base"] == "USD"
        assert res["rates"]["EUR"] == 0.92


def test_currency_timeout():
    with patch("httpx.Client.request", side_effect=httpx.TimeoutException("Timeout")):
        res = get_exchange_rates("USD", "EUR")
        assert "error" in res
        assert "timed out" in res["error"]


def test_currency_missing_base():
    res = get_exchange_rates("")
    assert "error" in res
    assert "required" in res["error"]


def test_currency_api_error_unsupported():
    mock_resp = MagicMock()
    mock_resp.status_code = 404
    with patch("httpx.Client.request", return_value=mock_resp):
        res = get_exchange_rates("XYZ", "USD")
        assert "error" in res
        assert "unsupported" in res["error"].lower()


def test_currency_cache_hit():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"base": "USD", "rates": {"EUR": 0.92}}

    with patch("httpx.Client.request", return_value=mock_resp) as mock_call:
        res1 = get_exchange_rates("USD", "EUR")
        assert mock_call.call_count == 1
        res2 = get_exchange_rates("USD", "EUR")
        assert res2 == res1
        assert mock_call.call_count == 1


def test_get_rates_for_itinerary():
    # Base USD, item in EUR: 1 EUR = 1.085 USD
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"base": "EUR", "rates": {"USD": 1.085}}

    itin = Itinerary(
        destination="Paris",
        currency="USD",
        days=[
            Day(
                day=1,
                items=[
                    CostItem(
                        name="Boulangerie",
                        category=Category.FOOD,
                        unit_price=10.0,
                        quantity=1,
                        unit_label="pastry",
                        per_traveler=False,
                        currency="EUR",
                        source="llm_estimate",
                    )
                ],
            )
        ],
    )

    with patch("httpx.Client.request", return_value=mock_resp):
        rates = get_rates(itin)
        assert "error" not in rates
        assert "EUR" in rates
        from decimal import Decimal
        assert rates["EUR"] == Decimal("1.085")


# ==================== PRICES (TAVILY) TOOL TESTS ====================

def test_prices_success(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-123")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "results": [
            {
                "title": "Hotel Paris Rates",
                "url": "https://hotels.com/paris",
                "content": "Average double room rate is 140 EUR per night.",
                "raw_html": "<p>hidden</p>",  # Must be omitted
            }
        ]
    }

    with patch("httpx.Client.request", return_value=mock_resp):
        res = search_prices("hotel price Paris April 2026")
        assert "error" not in res
        assert isinstance(res, list)
        assert len(res) == 1
        item = res[0]
        # Returns only {title, url, content} and nothing else
        assert set(item.keys()) == {"title", "url", "content"}
        assert item["title"] == "Hotel Paris Rates"


def test_prices_missing_key(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "")
    res = search_prices("flights")
    assert res == {"error": "Missing TAVILY_API_KEY"}


def test_prices_timeout(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    with patch("httpx.Client.request", side_effect=httpx.TimeoutException("Timeout")):
        res = search_prices("hotel")
        assert "error" in res
        assert "timed out" in res["error"]


def test_prices_api_error(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    mock_resp = MagicMock()
    mock_resp.status_code = 401
    with patch("httpx.Client.request", return_value=mock_resp):
        res = search_prices("museum")
        assert res == {"error": "Invalid TAVILY_API_KEY"}


def test_prices_cache_hit(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "results": [{"title": "Cached Title", "url": "http://example.com", "content": "Evidence"}]
    }

    with patch("httpx.Client.request", return_value=mock_resp) as mock_call:
        res1 = search_prices("train to Rome")
        assert mock_call.call_count == 1
        res2 = search_prices("train to Rome")
        assert res2 == res1
        assert mock_call.call_count == 1


# ==================== TOOL REGISTRY & DISPATCH TESTS ====================

def test_tool_registry_schemas():
    assert len(TOOL_SCHEMAS) >= 4
    tool_names = [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert "get_weather" in tool_names
    assert "search_places" in tool_names
    assert "get_exchange_rates" in tool_names
    assert "search_prices" in tool_names
    assert "submit_itinerary" in tool_names


def test_dispatch_known_tool():
    with patch("app.agent.tool_registry.get_weather", return_value={"city": "Rome"}):
        res = dispatch("get_weather", {"city": "Rome", "start_date": "2026-06-01", "end_date": "2026-06-02"})
        assert res == {"city": "Rome"}


def test_dispatch_unknown_tool():
    res = dispatch("non_existent_tool", {})
    assert "error" in res
    assert "Unknown tool" in res["error"]


def test_dispatch_catches_all_exceptions():
    with patch("app.agent.tool_registry.get_weather", side_effect=ZeroDivisionError("unexpected crash")):
        res = dispatch("get_weather", {"city": "Rome", "start_date": "2026-06-01", "end_date": "2026-06-02"})
        assert "error" in res
        assert "unexpected crash" in res["error"]
