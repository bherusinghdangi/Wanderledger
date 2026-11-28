import os
import time
from typing import Any, Dict, List, Union
import httpx
from ..services.cache import cached_tool

GEONAME_URL = "https://api.opentripmap.com/0.1/en/places/geoname"
RADIUS_URL = "https://api.opentripmap.com/0.1/en/places/radius"
TIMEOUT_SECONDS = 10.0

_INTEREST_TO_KINDS = {
    "art": "museums,cultural",
    "museums": "museums",
    "art & museums": "museums,cultural",
    "food": "foods",
    "dining": "foods",
    "food & dining": "foods",
    "fine dining": "foods",
    "historic": "historic",
    "historical": "historic",
    "historical sites": "historic",
    "history": "historic",
    "nature": "natural",
    "outdoors": "natural",
    "nature & outdoors": "natural",
    "parks": "natural",
    "gardens": "natural",
    "shopping": "shops",
    "shops": "shops",
    "architecture": "architecture",
    "nightlife": "amusements",
    "relaxation": "interesting_places",
    "temples": "religion",
    "theatre": "cultural",
    "technology": "interesting_places",
}


def _normalize_kinds(interests: Union[List[str], str]) -> str:
    """Maps UI or natural-language interests to valid OpenTripMap kinds tags."""
    raw_tokens: List[str] = []
    if isinstance(interests, list):
        raw_tokens = [str(i).strip().lower() for i in interests if str(i).strip()]
    elif isinstance(interests, str):
        raw_tokens = [p.strip().lower() for p in interests.split(",") if p.strip()]

    mapped: List[str] = []
    for tok in raw_tokens:
        if tok in _INTEREST_TO_KINDS:
            for k in _INTEREST_TO_KINDS[tok].split(","):
                if k not in mapped:
                    mapped.append(k)
        elif tok.replace("_", "").isalnum():
            if tok not in mapped:
                mapped.append(tok)
    return ",".join(mapped)


def _request_with_retry(method: str, url: str, max_retries: int = 3, **kwargs) -> httpx.Response:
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
def search_places(city: str, interests: Union[List[str], str] = "") -> Dict[str, Any]:
    """Searches attractions and points of interest using OpenTripMap.
    Returns real places only: xid, name, lat, lon, kinds. No prices.
    Returns {"error": "..."} if key is missing or request fails.
    """
    api_key = os.getenv("OPENTRIPMAP_API_KEY", "").strip()
    if not api_key:
        return {"error": "Missing OPENTRIPMAP_API_KEY"}

    if not city or not str(city).strip():
        return {"error": "City name is required"}

    try:
        # Step 1: Geocode city name via OpenTripMap geoname
        geo_resp = _request_with_retry(
            "GET",
            GEONAME_URL,
            params={"name": str(city).strip(), "apikey": api_key},
        )
        if geo_resp.status_code == 401:
            return {"error": "Invalid OPENTRIPMAP_API_KEY"}
        elif geo_resp.status_code != 200:
            return {"error": f"OpenTripMap geoname error: HTTP {geo_resp.status_code}"}

        geo_data = geo_resp.json()
        lat = geo_data.get("lat")
        lon = geo_data.get("lon")
        if lat is None or lon is None:
            return {"error": f"City '{city}' not found"}

        # Step 2: Search places in radius
        kinds = _normalize_kinds(interests)

        radius_params = {
            "radius": 10000,
            "lat": lat,
            "lon": lon,
            "limit": 20,
            "apikey": api_key,
        }
        if kinds:
            radius_params["kinds"] = kinds

        radius_resp = _request_with_retry("GET", RADIUS_URL, params=radius_params)
        if radius_resp.status_code == 400 and "kinds" in radius_params:
            radius_params.pop("kinds")
            radius_resp = _request_with_retry("GET", RADIUS_URL, params=radius_params)
        if radius_resp.status_code != 200:
            return {"error": f"OpenTripMap radius error: HTTP {radius_resp.status_code}"}

        data = radius_resp.json()

        # Parse real places only (must have a valid name)
        places = []
        raw_items = data.get("features", data) if isinstance(data, dict) else data
        if isinstance(raw_items, list):
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                if "properties" in item:
                    props = item["properties"]
                    name = str(props.get("name", "")).strip()
                    if not name:
                        continue
                    coords = item.get("geometry", {}).get("coordinates", [None, None])
                    item_lon = coords[0] if len(coords) > 0 else None
                    item_lat = coords[1] if len(coords) > 1 else None
                    xid = str(props.get("xid", ""))
                    item_kinds = str(props.get("kinds", ""))
                else:
                    name = str(item.get("name", "")).strip()
                    if not name:
                        continue
                    xid = str(item.get("xid", ""))
                    point = item.get("point", {})
                    item_lat = point.get("lat", item.get("lat"))
                    item_lon = point.get("lon", item.get("lon"))
                    item_kinds = str(item.get("kinds", ""))

                places.append({
                    "xid": xid,
                    "name": name,
                    "lat": item_lat,
                    "lon": item_lon,
                    "kinds": item_kinds,
                })

        return {"places": places}
    except httpx.TimeoutException:
        return {"error": "Places request timed out after 10s"}
    except Exception as exc:
        return {"error": str(exc)}
