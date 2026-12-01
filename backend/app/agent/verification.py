import datetime
from decimal import Decimal
import math
import re
from typing import Any, Dict, List, Optional, Tuple
from ..config import Config
from ..schemas.itinerary import Activity, Category, CostItem
from ..services.trust import is_host_trusted, normalize_host

INDICATIVE_TERMS_REGEX = re.compile(r"\b(from|starting|cheapest|lowest|average|typical)\b", re.IGNORECASE)
ROUND_TRIP_REGEX = re.compile(r"\b(round[\s-]trip|return)\b", re.IGNORECASE)
ONE_WAY_REGEX = re.compile(r"\b(one[\s-]way)\b", re.IGNORECASE)
PER_TRAVELER_REGEX = re.compile(r"\b(per\s+(?:person|traveler|adult))\b", re.IGNORECASE)
FEE_DISCOUNT_CONTEXT_REGEX = re.compile(
    r"\b(off|save|savings?|discounts?|cashback|coupons?|promos?|offers?|fees?|convenience|charges?|deposits?|refunds?|rewards?|bonus(?:es)?)\b",
    re.IGNORECASE,
)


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


def parse_numeric_token(tok: str) -> List[Decimal]:
    """Parses a numeric token handling US/UK (1,234.56), EU (1.299,00 / 1.234),
    and Indian lakh (1,23,456) separators and decimals.
    Returns candidate Decimal values for the whole token.
    """
    candidates: List[Decimal] = []
    if "." in tok and "," in tok:
        if tok.rfind(",") > tok.rfind("."):
            # E.g. 1.299,00 -> '.' is thousands, ',' is decimal
            std = tok.replace(".", "").replace(",", ".")
        else:
            # E.g. 1,299.00 or 1,23,456.00 -> ',' is thousands, '.' is decimal
            std = tok.replace(",", "")
        try:
            candidates.append(Decimal(std))
        except Exception:
            pass
    elif "." in tok:
        # E.g. 1.299 (thousands) vs 45.50 (decimal)
        try:
            candidates.append(Decimal(tok))
        except Exception:
            pass
        if re.match(r"^\d{1,3}(?:\.\d{3})+$", tok):
            try:
                candidates.append(Decimal(tok.replace(".", "")))
            except Exception:
                pass
    elif "," in tok:
        # E.g. 1,23,456 (lakh) or 7,500 (thousands) vs 45,50 (EU decimal)
        if re.match(r"^\d{1,2}(?:,\d{2})*,\d{3}$", tok) or re.match(r"^\d{1,3}(?:,\d{3})+$", tok):
            try:
                candidates.append(Decimal(tok.replace(",", "")))
            except Exception:
                pass
        elif re.match(r"^\d+,\d{1,2}$", tok):
            try:
                candidates.append(Decimal(tok.replace(",", ".")))
            except Exception:
                pass
        else:
            try:
                candidates.append(Decimal(tok.replace(",", "")))
            except Exception:
                pass
            try:
                candidates.append(Decimal(tok.replace(",", ".")))
            except Exception:
                pass
    else:
        try:
            candidates.append(Decimal(tok))
        except Exception:
            pass
    return candidates


def find_price_matches(quote: str, unit_price: Decimal) -> List[Dict[str, Any]]:
    """Finds all whole numeric tokens in quote whose normalized value equals unit_price.
    Returns list of {'start': int, 'end': int, 'token': str}.
    """
    if not quote:
        return []

    target = unit_price.normalize() if hasattr(unit_price, "normalize") else Decimal(str(unit_price))
    target_int = int(unit_price) if unit_price % 1 == 0 else None

    matches: List[Dict[str, Any]] = []
    for m in re.finditer(r"(?<!\d)\d+(?:[.,]\d+)*(?!\d)", quote):
        tok = m.group(0)
        for cand in parse_numeric_token(tok):
            if cand == target or (target_int is not None and cand == target_int):
                matches.append({"start": m.start(), "end": m.end(), "token": tok})
                break
    return matches


def match_price_in_quote(quote: str, unit_price: Decimal) -> bool:
    """Checks whether unit_price equals a whole numeric token in the quote.
    Handles currency symbols/codes, thousands separators (1,234 / 1.234 / 1,23,456), and decimals.
    A substring of a longer number never matches.
    """
    return len(find_price_matches(quote, unit_price)) > 0


def _detect_currency_codes(text: str) -> set:
    """Detects currency codes from symbols and ISO codes in a text snippet."""
    codes = set()
    if "₹" in text or re.search(r"(?<![A-Za-z])rs\.?(?=\s*\d|\b)", text, re.IGNORECASE) or re.search(r"\binr\b", text, re.IGNORECASE):
        codes.add("INR")
    if "€" in text or re.search(r"\beur\b", text, re.IGNORECASE):
        codes.add("EUR")
    if "£" in text or re.search(r"\bgbp\b", text, re.IGNORECASE):
        codes.add("GBP")
    if re.search(r"(?<![A-Za-z])\$", text) or re.search(r"\bus\$|\busd\b", text, re.IGNORECASE):
        codes.add("USD")
    if "¥" in text or re.search(r"\bjpy\b", text, re.IGNORECASE):
        codes.add("JPY")
    for m in re.finditer(r"\b([A-Za-z]{3})\b", text):
        codes.add(m.group(1).upper())
    return codes


def has_matching_currency_marker(quote: str, start: int, end: int, expected_currency: str) -> bool:
    """Checks whether the matched token has a nearby currency marker matching expected_currency."""
    exp = str(expected_currency).strip().upper()
    immediate = quote[max(0, start - 5):min(len(quote), end + 5)]
    imm_codes = _detect_currency_codes(immediate)
    known_symbols = {"INR", "EUR", "GBP", "USD", "JPY"}
    # If an explicit currency symbol/code is immediately adjacent, it must match expected_currency
    if imm_codes & known_symbols:
        return exp in imm_codes
    if exp in imm_codes:
        return True

    nearby = quote[max(0, start - 20):min(len(quote), end + 20)]
    return exp in _detect_currency_codes(nearby)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Computes great-circle distance in kilometers between two (lat, lon) coordinates."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def check_plausibility(item: CostItem, ctx: "RunContext") -> Tuple[Optional[str], Optional[str]]:
    """Checks flight and lodging price plausibility against configurable USD sanity limits.
    Returns (rejection_error, unpriced_reason).
    If coordinates (for flights) or USD exchange rates are unavailable, returns (None, 'plausibility not checked').
    """
    if item.source != "web":
        return None, None

    cat_val = item.category.value if hasattr(item.category, "value") else str(item.category)
    if cat_val not in ("flight", "lodging"):
        return None, None

    curr = str(item.currency).strip().upper()
    if curr == "USD":
        usd_rate = Decimal("1.0")
    else:
        usd_rate = getattr(ctx, "usd_rates", {}).get(curr)

    if cat_val == "flight":
        orig = getattr(ctx, "origin_coords", None)
        dest = getattr(ctx, "destination_coords", None)
        if orig is None or dest is None or usd_rate is None:
            return None, "plausibility not checked"
        dist_km = haversine_km(orig[0], orig[1], dest[0], dest[1])
        amount_usd = float(Decimal(str(item.unit_price)) * Decimal(str(usd_rate)))
        min_per_km = float(getattr(Config, "FLIGHT_MIN_USD_PER_KM", 0.008))
        min_usd = min_per_km * dist_km
        if amount_usd < min_usd:
            return (
                f"Flight item '{item.name}' price ${amount_usd:.2f} USD is implausibly low for "
                f"{dist_km:.0f} km (minimum ${min_usd:.2f} USD at ${min_per_km}/km).",
                None,
            )

    elif cat_val == "lodging":
        if usd_rate is None:
            return None, "plausibility not checked"
        amount_usd = float(Decimal(str(item.unit_price)) * Decimal(str(usd_rate)))
        min_lodging = float(getattr(Config, "LODGING_MIN_USD_PER_NIGHT", 3))
        if amount_usd < min_lodging:
            return (
                f"Lodging item '{item.name}' price ${amount_usd:.2f} USD per night is implausibly low "
                f"(minimum ${min_lodging:.2f} USD/night).",
                None,
            )

    return None, None


class RunContext:
    """Holds tool results recorded during one agent planning run.
    Stores:
    - places: dict of xid -> place info returned by search_places
    - web_results: dict of url -> content string returned by search_prices
    - weather: weather forecast result
    - trip_start, trip_end: optional trip date boundaries
    """

    def __init__(
        self,
        trip_start: Optional[Any] = None,
        trip_end: Optional[Any] = None,
        origin_coords: Optional[Tuple[float, float]] = None,
        destination_coords: Optional[Tuple[float, float]] = None,
        usd_rates: Optional[Dict[str, Decimal]] = None,
    ):
        self.places: Dict[str, Dict[str, Any]] = {}
        self.web_results: Dict[str, str] = {}
        self.source_map: Dict[str, str] = {}
        self.weather: Optional[Dict[str, Any]] = None
        self.trip_start = trip_start
        self.trip_end = trip_end
        self.origin_coords = origin_coords
        self.destination_coords = destination_coords
        self.usd_rates: Dict[str, Decimal] = dict(usd_rates or {})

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

    # (a) URL check & trusted-source allowlist check for flights/lodging
    cat_val = item.category.value if hasattr(item.category, "value") else str(item.category)
    if cat_val in ("flight", "lodging") and not is_host_trusted(url, cat_val):
        failures.append(
            f"Item '{item.name}': source host not on the trusted list ({normalize_host(url)})."
        )

    if not ctx.has_url(url):
        failures.append(
            f"Item '{item.name}' evidence URL '{url}' was not returned by search_prices in this run."
        )
        content = None
    else:
        content = ctx.get_content(url)

    # (b) Quote substring check
    quote_in_content = True
    if content is not None:
        norm_quote = collapse_whitespace(quote)
        norm_content = collapse_whitespace(content)
        if norm_quote not in norm_content:
            quote_in_content = False
            failures.append(
                f"Item '{item.name}' evidence quote was not found in content from '{url}'. "
                f"Quote must be an exact substring of the search result."
            )

    # (c) Unit price digits, context filter, and currency marker checks
    cat_val = item.category.value if hasattr(item.category, "value") else str(item.category)
    price_matches = find_price_matches(quote, item.unit_price)
    if not price_matches:
        failures.append(
            f"Unit price {item.unit_price} was not found in evidence quote '{quote}' for item '{item.name}'."
        )
    elif quote_in_content:
        # Context filter: reject when matched token sits within 40 chars of fee/discount words
        non_fee_matches = []
        for pm in price_matches:
            ctx_window = quote[max(0, pm["start"] - 40):min(len(quote), pm["end"] + 40)]
            if not FEE_DISCOUNT_CONTEXT_REGEX.search(ctx_window):
                non_fee_matches.append(pm)

        if not non_fee_matches:
            failures.append(
                f"Item '{item.name}': the number appears as a fee or discount, not a fare."
            )
        elif cat_val in ("flight", "lodging"):
            # Currency marker check for flights and lodging
            curr_matches = [
                pm for pm in non_fee_matches
                if has_matching_currency_marker(quote, pm["start"], pm["end"], item.currency)
            ]
            if not curr_matches:
                failures.append(
                    f"Item '{item.name}': price has no currency marker in the quote matching {item.currency}."
                )

    # (c2) Plausibility checks (flight distance USD/km and lodging USD/night)
    plaus_err, _ = check_plausibility(item, ctx)
    if plaus_err:
        failures.append(plaus_err)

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
