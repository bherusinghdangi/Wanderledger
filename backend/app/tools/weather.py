import time
from typing import Any, Dict
import httpx
from ..services.cache import cached_tool

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 10.0


def _request_with_retry(method: str, url: str, max_retries: int = 3, **kwargs) -> httpx.Response:
    """Performs HTTP request with 10s timeout and exponential backoff retry on network failures."""
    timeout = kwargs.pop("timeout", TIMEOUT_SECONDS)
    last_exc = None
    for attempt in range(max_retries):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.request(method, url, **kwargs)
                if resp.status_code >= 500 and attempt < max_retries - 1:
                    time.sleep(0.1 * (2 ** attempt))
                    continue
                return resp
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep(0.1 * (2 ** attempt))
            else:
                raise
    if last_exc:
        raise last_exc
    return resp


@cached_tool()
def get_weather(city: str, start_date: str, end_date: str) -> Dict[str, Any]:
    """Fetches geocoding and daily weather forecast from Open-Meteo.
    Dates outside the forecast horizon return {"error": "no forecast available for these dates"}.
    Never raises; returns dict or {"error": "..."}.
    """
    if not city or not str(city).strip():
        return {"error": "City name is required"}

    try:
        # Step 1: Geocode city name to lat/lon
        geo_resp = _request_with_retry(
            "GET",
            GEOCODING_URL,
            params={"name": str(city).strip(), "count": 1, "language": "en", "format": "json"},
        )
        if geo_resp.status_code != 200:
            return {"error": f"Geocoding service returned HTTP {geo_resp.status_code}"}

        geo_data = geo_resp.json()
        results = geo_data.get("results")
        if not results:
            return {"error": f"City '{city}' not found"}

        lat = results[0]["latitude"]
        lon = results[0]["longitude"]

        # Step 2: Fetch forecast
        forecast_params = {
            "latitude": lat,
            "longitude": lon,
            "start_date": str(start_date).strip(),
            "end_date": str(end_date).strip(),
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode",
            "timezone": "auto",
        }
        forecast_resp = _request_with_retry("GET", FORECAST_URL, params=forecast_params)

        if forecast_resp.status_code == 400:
            return {"error": "no forecast available for these dates"}
        elif forecast_resp.status_code != 200:
            return {"error": f"Weather API error: HTTP {forecast_resp.status_code}"}

        data = forecast_resp.json()
        if data.get("error"):
            return {"error": "no forecast available for these dates"}

        return {
            "city": city,
            "latitude": lat,
            "longitude": lon,
            "daily": data.get("daily", {}),
        }
    except httpx.TimeoutException:
        return {"error": "Weather request timed out after 10s"}
    except Exception as exc:
        return {"error": str(exc)}
