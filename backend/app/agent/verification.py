import datetime
from decimal import Decimal
import re
from typing import Any, Dict, List, Optional
from ..schemas.itinerary import Activity, Category, CostItem

INDICATIVE_TERMS_REGEX = re.compile(r"\b(from|starting|cheapest|lowest|average|typical)\b", re.IGNORECASE)
ROUND_TRIP_REGEX = re.compile(r"\b(round[\s-]trip|return)\b", re.IGNORECASE)
ONE_WAY_REGEX = re.compile(r"\b(one[\s-]way)\b", re.IGNORECASE)
PER_TRAVELER_REGEX = re.compile(r"\b(per\s+(?:person|traveler|adult))\b", re.IGNORECASE)


def quote_contains_date_in_range(quote: str, start_date: Any, end_date: Any) -> bool:
    """Checks whether the quote text contains any date inside the trip's date range [start_date, end_date]."""
    if not quote or not start_date or not end_date:
        return False

    if isinstance(start_date, str):
        try:
            start_date = datetime.date.fromisoformat(start_date)
        except Exception:
            return False
    elif hasattr(start_date, "date") and callable(getattr(start_date, "date")):
        start_date = start_date.date()

    if isinstance(end_date, str):
        try:
            end_date = datetime.date.fromisoformat(end_date)
        except Exception:
            return False
    elif hasattr(end_date, "date") and callable(getattr(end_date, "date")):
        end_date = end_date.date()

    if not isinstance(start_date, datetime.date) or not isinstance(end_date, datetime.date):
        return False

    quote_lower = quote.lower()

    # Step-by-step day check within range
    curr = start_date
    delta = datetime.timedelta(days=1)

    while curr <= end_date:
        iso = curr.isoformat()
        if iso in quote_lower:
            return True

        month_name = curr.strftime("%B").lower()
        month_abbr = curr.strftime("%b").lower()
        day_str = str(curr.day)
        day_padded = f"{curr.day:02d}"

        patterns = [
            rf"\b{month_name}\s+{day_str}\b",
            rf"\b{month_name}\s+{day_padded}\b",
            rf"\b{month_abbr}\s+{day_str}\b",
            rf"\b{month_abbr}\s+{day_padded}\b",
            rf"\b{day_str}\s+{month_name}\b",
            rf"\b{day_str}\s+{month_abbr}\b",
            rf"\b{day_padded}\s+{month_name}\b",
            rf"\b{day_padded}\s+{month_abbr}\b",
            rf"\b{day_str}(?:st|nd|rd|th)\s+{month_name}\b",
            rf"\b{day_str}(?:st|nd|rd|th)\s+{month_abbr}\b",
            rf"\b{curr.month}/{curr.day}\b",
            rf"\b{curr.day}/{curr.month}\b",
            rf"\b{curr.month:02d}/{curr.day:02d}\b",
            rf"\b{curr.day:02d}/{curr.month:02d}\b",
        ]
        for pat in patterns:
            if re.search(pat, quote_lower):
                return True

        curr += delta

    # Also check if quote mentions a range encompassing start and end day, e.g. "Dec 3-12" or "Dec 3 - Dec 12"
    m_abbr = start_date.strftime("%b").lower()
    m_full = start_date.strftime("%B").lower()
    range_pats = [
        rf"\b{m_abbr}\.?\s*{start_date.day}\s*[-–—to]+\s*{end_date.day}\b",
        rf"\b{m_full}\s*{start_date.day}\s*[-–—to]+\s*{end_date.day}\b",
        rf"\b{start_date.day}\s*[-–—to]+\s*{end_date.day}\s*{m_abbr}\b",
        rf"\b{start_date.day}\s*[-–—to]+\s*{end_date.day}\s*{m_full}\b",
    ]
    for pat in range_pats:
        if re.search(pat, quote_lower):
            return True

    return False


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
    - trip_start, trip_end: optional trip date boundaries
    """

    def __init__(self, trip_start: Optional[Any] = None, trip_end: Optional[Any] = None):
        self.places: Dict[str, Dict[str, Any]] = {}
        self.web_results: Dict[str, str] = {}
        self.source_map: Dict[str, str] = {}
        self.weather: Optional[Dict[str, Any]] = None
        self.trip_start = trip_start
        self.trip_end = trip_end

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
        """Looks up stored content for a URL or source_id, checking exact and trailing-slash variants."""
        u = str(url).strip()
        if u in self.source_map:
            u = self.source_map[u]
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


def verify_evidence(
    item: CostItem,
    ctx: RunContext,
    trip_start: Optional[Any] = None,
    trip_end: Optional[Any] = None,
) -> List[str]:
    """Verifies evidence for an item against results returned by search_prices in this run:
    (a) item.evidence.url was returned by search_prices in this run;
    (b) item.evidence.quote is a substring of that result's content (case-insensitive, whitespace collapsed);
    (c) the digits of unit_price appear in the quote (handling separator variants);
    (d) price honesty verification:
        - If quote contains 'from', 'starting', 'cheapest', 'lowest', 'average' or 'typical',
          price_basis cannot be 'specific_dates'.
        - price_basis may be 'specific_dates' only if quote contains a date inside trip date range.
        - trip_type 'round_trip' requires quote to contain 'round trip', 'round-trip' or 'return';
          'one_way' requires 'one way' or 'one-way'.
        - per_traveler=True only if quote contains 'per person', 'per traveler' or 'per adult'.
    llm_estimate items skip verification and return [].
    Returns a list of specific failure strings, empty if verified.
    """
    if item.source != "web":
        return []

    if not item.evidence:
        return [f"Item '{item.name}' has source='web' but is missing evidence."]

    failures: List[str] = []
    url = item.evidence.url.strip()
    if url in ctx.source_map:
        url = ctx.source_map[url]
        item.evidence.url = url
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

    # (d) Price basis verification:
    # Rule: If the quote contains "from", "starting", "cheapest", "lowest", "average" or "typical",
    # price_basis cannot be "specific_dates".
    basis = getattr(item, "price_basis", "unknown")
    matched_term = INDICATIVE_TERMS_REGEX.search(quote)
    if matched_term and basis == "specific_dates":
        failures.append(
            f"Item '{item.name}' has price_basis='specific_dates', but its quote contains indicative wording "
            f"('{matched_term.group(0)}'). price_basis must be 'lowest_any_date', 'typical', or 'unknown'."
        )

    # Rule: price_basis may be "specific_dates" only if quote contains a date inside trip's date range.
    if basis == "specific_dates":
        effective_start = trip_start if trip_start is not None else getattr(ctx, "trip_start", None)
        effective_end = trip_end if trip_end is not None else getattr(ctx, "trip_end", None)
        if not quote_contains_date_in_range(quote, effective_start, effective_end):
            failures.append(
                f"Item '{item.name}' has price_basis='specific_dates', but its quote does not contain a date "
                f"inside the trip's date range ({effective_start} to {effective_end})."
            )

    # Rule: Flight trip_type verification:
    # trip_type "round_trip" requires quote to contain "round trip", "round-trip" or "return";
    # "one_way" requires "one way" or "one-way".
    cat_val = item.category.value if hasattr(item.category, "value") else str(item.category)
    trip_type = getattr(item, "trip_type", None)
    if cat_val == "flight" and trip_type:
        if trip_type == "round_trip" and not ROUND_TRIP_REGEX.search(quote):
            failures.append(
                f"Flight item '{item.name}' has trip_type='round_trip', but quote does not contain "
                f"'round trip', 'round-trip', or 'return'."
            )
        elif trip_type == "one_way" and not ONE_WAY_REGEX.search(quote):
            failures.append(
                f"Flight item '{item.name}' has trip_type='one_way', but quote does not contain "
                f"'one way' or 'one-way'."
            )

    # Rule: per_traveler=true only if quote contains "per person", "per traveler" or "per adult".
    if item.per_traveler:
        if not PER_TRAVELER_REGEX.search(quote):
            failures.append(
                f"Item '{item.name}' has per_traveler=True, but quote does not contain 'per person', "
                f"'per traveler', or 'per adult'. Set per_traveler=False (unspecified traveler basis)."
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

    # Check name (case-insensitive stripped match, allowing prefix match when truncated)
    expected_name = str(place.get("name", "")).strip()
    actual_name = str(activity.name).strip()
    if (
        actual_name.lower() != expected_name.lower()
        and not (
            expected_name.lower().startswith(actual_name.lower())
            or actual_name.lower().startswith(expected_name.lower()[:30])
        )
    ):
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
