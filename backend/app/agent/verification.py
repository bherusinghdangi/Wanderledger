from decimal import Decimal
import re
from typing import Any, Dict, List, Optional
from ..schemas.itinerary import Activity, CostItem


def collapse_whitespace(text: str) -> str:
    """Collapses all consecutive whitespace characters into a single space and strips ends."""
    if not text:
        return ""
    return " ".join(str(text).split()).strip().lower()


def match_price_in_quote(quote: str, unit_price: Decimal) -> bool:
    """Checks whether the digits of unit_price appear in the quote.
    Ignores thousands separators; accepts '.' and ',' as decimal marks
    (so 1,299.00, 1.299,00 and 1299 all match 1299).
    """
    if not quote:
        return False

    target = unit_price.normalize() if hasattr(unit_price, "normalize") else Decimal(str(unit_price))
    target_int = int(unit_price) if unit_price % 1 == 0 else None

    # Find candidate number tokens: digits with optional periods or commas (works even adjacent to currency symbols/units)
    tokens = re.findall(r"(?<!\d)\d+(?:[.,]\d+)*(?!\d)", quote)

    for tok in tokens:
        candidates = set()

        # Interpretation 1: Clean all separators as integer/raw digits
        cleaned_no_sep = re.sub(r"[.,]", "", tok)
        try:
            candidates.add(Decimal(cleaned_no_sep))
        except Exception:
            pass

        # Interpretation 2: Token contains both '.' and ','
        if "." in tok and "," in tok:
            if tok.rfind(",") > tok.rfind("."):
                # E.g. 1.299,00 -> '.' is thousand, ',' is decimal
                std = tok.replace(".", "").replace(",", ".")
            else:
                # E.g. 1,299.00 -> ',' is thousand, '.' is decimal
                std = tok.replace(",", "")
            try:
                candidates.add(Decimal(std))
            except Exception:
                pass
        elif "." in tok:
            # E.g. 45.50 (decimal) OR 1.299 (thousand separator)
            try:
                candidates.add(Decimal(tok))
            except Exception:
                pass
            try:
                candidates.add(Decimal(tok.replace(".", "")))
            except Exception:
                pass
        elif "," in tok:
            # E.g. 45,50 (decimal) OR 1,299 (thousand separator)
            try:
                candidates.add(Decimal(tok.replace(",", ".")))
            except Exception:
                pass
            try:
                candidates.add(Decimal(tok.replace(",", "")))
            except Exception:
                pass
        else:
            try:
                candidates.add(Decimal(tok))
            except Exception:
                pass

        for cand in candidates:
            if cand == target:
                return True
            if target_int is not None and cand == target_int:
                return True

    return False


class RunContext:
    """Holds tool results recorded during one agent planning run.
    Stores:
    - places: dict of xid -> place info returned by search_places
    - web_results: dict of url -> content string returned by search_prices
    - weather: weather forecast result
    """

    def __init__(self):
        self.places: Dict[str, Dict[str, Any]] = {}
        self.web_results: Dict[str, str] = {}
        self.weather: Optional[Dict[str, Any]] = None

    def record_tool_result(self, name: str, result: Any) -> None:
        """Records results from search_places, search_prices, and get_weather."""
        if not result or not isinstance(result, (dict, list)):
            return

        # Skip recording if result contains an error
        if isinstance(result, dict) and "error" in result:
            return

        if name == "search_places":
            places_list = result.get("places", []) if isinstance(result, dict) else result
            if isinstance(places_list, list):
                for p in places_list:
                    if isinstance(p, dict) and p.get("xid"):
                        xid = str(p["xid"]).strip()
                        self.places[xid] = p

        elif name == "search_prices":
            items = result.get("results", []) if isinstance(result, dict) else result
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("url"):
                        url = str(item["url"]).strip()
                        content = str(item.get("content", ""))
                        self.web_results[url] = content

        elif name == "get_weather":
            if isinstance(result, dict):
                self.weather = result

    def get_content(self, url: str) -> Optional[str]:
        """Looks up stored content for a URL, checking exact and trailing-slash variants."""
        u = str(url).strip()
        if u in self.web_results:
            return self.web_results[u]
        if u.rstrip("/") in self.web_results:
            return self.web_results[u.rstrip("/")]
        if (u + "/") in self.web_results:
            return self.web_results[u + "/"]
        return None

    def has_url(self, url: str) -> bool:
        """Checks if a URL was returned by search_prices in this run."""
        return self.get_content(url) is not None


def verify_evidence(item: CostItem, ctx: RunContext) -> List[str]:
    """Verifies evidence for an item against results returned by search_prices in this run:
    (a) item.evidence.url was returned by search_prices in this run;
    (b) item.evidence.quote is a substring of that result's content (case-insensitive, whitespace collapsed);
    (c) the digits of unit_price appear in the quote (handling separator variants).
    llm_estimate items skip verification and return [].
    Returns a list of specific failure strings, empty if verified.
    """
    if item.source != "web":
        return []

    if not item.evidence:
        return [f"Item '{item.name}' has source='web' but is missing evidence."]

    failures: List[str] = []
    url = item.evidence.url.strip()
    quote = item.evidence.quote

    # (a) URL check
    if not ctx.has_url(url):
        failures.append(
            f"Item '{item.name}' evidence URL '{url}' was not returned by search_prices in this run."
        )
        content = None
    else:
        content = ctx.get_content(url)

    # (b) Quote substring check
    if content is not None:
        norm_quote = collapse_whitespace(quote)
        norm_content = collapse_whitespace(content)
        if norm_quote not in norm_content:
            failures.append(
                f"Item '{item.name}' evidence quote was not found in content from '{url}'. "
                f"Quote must be an exact substring of the search result."
            )

    # (c) Unit price digits check
    if not match_price_in_quote(quote, item.unit_price):
        failures.append(
            f"Unit price {item.unit_price} was not found in evidence quote '{quote}' for item '{item.name}'."
        )

    return failures


def verify_activity(activity: Activity, ctx: RunContext) -> List[str]:
    """Verifies that activity.xid was returned by search_places in this run,
    and that name, lat, and lon match that place.
    Returns a list of specific failure strings, empty if verified.
    """
    if not activity.xid:
        return [
            f"Activity '{activity.name}' is missing an xid. "
            f"xid must be one returned by search_places in this run."
        ]

    xid = str(activity.xid).strip()
    if xid not in ctx.places:
        return [
            f"Activity '{activity.name}' has unknown xid '{xid}'. "
            f"xid must be one returned by search_places in this run."
        ]

    place = ctx.places[xid]
    failures: List[str] = []

    # Check name (case-insensitive stripped match)
    expected_name = str(place.get("name", "")).strip()
    actual_name = str(activity.name).strip()
    if actual_name.lower() != expected_name.lower():
        failures.append(
            f"Activity name '{activity.name}' does not match place name '{expected_name}' for xid '{xid}'."
        )

    # Check latitude
    place_lat = place.get("lat")
    if place_lat is not None and activity.lat is not None:
        if abs(float(activity.lat) - float(place_lat)) > 0.001:
            failures.append(
                f"Activity latitude {activity.lat} does not match place latitude {place_lat} for xid '{xid}'."
            )
    elif (place_lat is None) != (activity.lat is None):
        failures.append(
            f"Activity latitude {activity.lat} does not match place latitude {place_lat} for xid '{xid}'."
        )

    # Check longitude
    place_lon = place.get("lon")
    if place_lon is not None and activity.lon is not None:
        if abs(float(activity.lon) - float(place_lon)) > 0.001:
            failures.append(
                f"Activity longitude {activity.lon} does not match place longitude {place_lon} for xid '{xid}'."
            )
    elif (place_lon is None) != (activity.lon is None):
        failures.append(
            f"Activity longitude {activity.lon} does not match place longitude {place_lon} for xid '{xid}'."
        )

    return failures
