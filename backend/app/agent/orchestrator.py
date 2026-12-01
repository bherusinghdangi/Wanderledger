from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import logging
import os
import re
import time
from typing import Any, Dict, Generator, List, Optional, Tuple, Union
from urllib.parse import urlparse
import uuid

from google.genai import types

from ..budget.engine import check_budget, summarize
from ..config import Config
from ..llm.client import (
    LLMResponse,
    execute_chain_call,
    governor,
)
from ..schemas.itinerary import CostItem, Day, Itinerary, Unpriced
from ..schemas.trip_request import TripRequest
from ..services.trust import get_trusted_domains, is_host_trusted, normalize_host
from ..tools.currency import get_exchange_rates, get_rates
from ..tools.places import search_places
from ..tools.prices import search_prices
from ..tools.weather import geocode_city, get_weather
from .prompts import (
    SYNTHESIS_SYSTEM_PROMPT,
    build_fact_pack_user_prompt,
    build_repair_prompt,
    build_revision_prompt,
    build_system_prompt,
    build_user_prompt,
)
from .tool_registry import (
    SUBMIT_ITINERARY_SCHEMA,
    dispatch,
    get_gemini_submit_tool,
    get_groq_submit_tool,
)
from .verification import (
    INDICATIVE_TERMS_REGEX,
    ONE_WAY_REGEX,
    PER_TRAVELER_REGEX,
    ROUND_TRIP_REGEX,
    RunContext,
    check_plausibility,
    collapse_whitespace,
    find_price_matches,
    match_price_in_quote,
    quote_contains_date_in_range,
    verify_activity,
    verify_evidence,
)

logger = logging.getLogger("travel_planner.orchestrator")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [travel_planner.orchestrator] %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def _format_event(event_type: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Wraps event type and data dict for SSE generator consumption."""
    return {"type": event_type, "data": data}


def _parse_json_container(val: Any) -> Any:
    """Parses JSON-stringified list/object values emitted by some LLM providers."""
    if isinstance(val, str):
        s = val.strip()
        if s.startswith(("[", "{")):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, (list, dict)):
                    return parsed
            except Exception:
                pass
    return val


def _normalize_submit_args(args: Any) -> Any:
    """Normalizes structural fields of submit_itinerary without altering text fields."""
    if not isinstance(args, dict):
        return args
    out = dict(args)
    for top_key in ("days", "unpriced"):
        if top_key in out:
            out[top_key] = _parse_json_container(out[top_key])
    if isinstance(out.get("days"), list):
        clean_days = []
        for day in out["days"]:
            d = _parse_json_container(day)
            if isinstance(d, dict):
                d = dict(d)
                for day_key in ("activities", "items"):
                    if day_key in d:
                        d[day_key] = _parse_json_container(d[day_key])
                if isinstance(d.get("activities"), list):
                    clean_acts = []
                    for act in d["activities"]:
                        a = _parse_json_container(act)
                        if isinstance(a, dict):
                            a = dict(a)
                        clean_acts.append(a)
                    d["activities"] = clean_acts
                if isinstance(d.get("items"), list):
                    clean_items = []
                    for itm in d["items"]:
                        it = _parse_json_container(itm)
                        if isinstance(it, dict):
                            it = dict(it)
                            if "name" in it and it["name"]:
                                it["name"] = str(it["name"])[:50]
                            if "evidence" in it:
                                ev = _parse_json_container(it["evidence"])
                                if it.get("source") == "llm_estimate" and isinstance(ev, dict) and not ev:
                                    ev = None
                                it["evidence"] = ev
                        clean_items.append(it)
                    d["items"] = clean_items
            clean_days.append(d)
        out["days"] = clean_days
    return out


def build_research_queries(req: TripRequest) -> List[str]:
    """Builds at most 5 pricing search query strings in code from the request:
    1. flights (respect trip_type)
    2. lodging for the travel style
    3. daily food cost
    4. local transport cost
    5. paid attractions
    """
    month_year = req.start_date.strftime("%B %Y")
    queries = []

    # 1. Flights (respect trip_type: round trip or one way)
    flight_type = "one way" if getattr(req, "trip_type", None) == "one_way" else "round trip"
    if req.origin.strip().lower() != req.destination.strip().lower():
        queries.append(f"{req.origin} to {req.destination} flight {flight_type} {month_year} price")
    else:
        queries.append(f"{req.destination} flight excursion {flight_type} {month_year} price")

    # 2. Lodging for travel style
    queries.append(f"{req.style} hotels in {req.destination} price per night {req.currency}")

    # 3. Daily food cost
    queries.append(f"daily food and meal cost in {req.destination} {req.style} budget price")

    # 4. Local transport cost
    queries.append(f"public transit metro bus ticket pass cost in {req.destination} price")

    # 5. Paid attractions
    queries.append(f"top attractions museums admission ticket prices in {req.destination}")

    search_cap = getattr(Config, "SEARCH_CAP_BASE", 5)
    return queries[:search_cap]


def _infer_query_category(query: str) -> str:
    """Infers whether a pricing search query is for 'flight', 'lodging', or 'other'."""
    ql = str(query or "").lower()
    if "flight" in ql or "airfare" in ql:
        return "flight"
    if "lodging" in ql or "hotel" in ql or "hostel" in ql:
        return "lodging"
    return "other"


def build_fact_pack(
    req: TripRequest,
    weather_res: Any,
    places_res: Any,
    price_results: List[Tuple[str, Any]],
    ctx: RunContext,
    max_input_tokens: int = 4000,
) -> Tuple[Dict[str, Any], str]:
    """Builds a compact Fact Pack JSON payload strictly under max_input_tokens.
    Stores full URLs and identical 300-char truncated content in ctx.
    Maps result ids (r1, r2, ...) to URLs in ctx.source_map.
    """
    # 1. Request fields
    req_dict = {
        "origin": req.origin,
        "destination": req.destination,
        "start_date": req.start_date.isoformat(),
        "end_date": req.end_date.isoformat(),
        "days_count": (req.end_date - req.start_date).days + 1,
        "budget": float(req.budget),
        "currency": req.currency,
        "travelers": req.travelers,
        "interests": req.interests,
        "style": req.style,
        "trip_type": getattr(req, "trip_type", "round_trip"),
    }

    # 2. Weather per day
    weather_days = []
    if isinstance(weather_res, dict) and "days" in weather_res:
        for d in weather_res["days"]:
            if isinstance(d, dict):
                weather_days.append({
                    "date": d.get("date"),
                    "min": d.get("min_temp"),
                    "max": d.get("max_temp"),
                    "rain_pct": d.get("rain_pct", 0),
                    "condition": d.get("condition", "clear"),
                })
    elif isinstance(weather_res, dict) and "daily" in weather_res:
        times = weather_res["daily"].get("time", [])
        mins = weather_res["daily"].get("temperature_2m_min", [])
        maxs = weather_res["daily"].get("temperature_2m_max", [])
        precips = weather_res["daily"].get("precipitation_probability_max", [])
        for i, t in enumerate(times):
            weather_days.append({
                "date": t,
                "min": mins[i] if i < len(mins) else None,
                "max": maxs[i] if i < len(maxs) else None,
                "rain_pct": precips[i] if i < len(precips) else 0,
            })

    # 3. Up to 12 places
    places_list = []
    raw_places = places_res.get("places", []) if isinstance(places_res, dict) else (places_res if isinstance(places_res, list) else [])
    for p in raw_places[:12]:
        if isinstance(p, dict) and p.get("xid"):
            xid = str(p["xid"]).strip()
            ctx.places[xid] = p
            kinds_raw = p.get("kinds", "")
            kinds_first_two = [k.strip() for k in str(kinds_raw).split(",") if k.strip()][:2]
            places_list.append({
                "xid": xid,
                "name": p.get("name", "")[:50],
                "kinds": kinds_first_two,
            })

    # 4. Price results as {id: "r1", host, trusted, content (300 chars max)}
    # Include only trusted results for flights and lodging (trusted: true);
    # other categories may use any host (trusted: false).
    price_items = []
    r_idx = 1
    _price_hint_re = re.compile(r"(?:[₹$€£¥]|INR|USD|EUR|GBP|Rs\.?)\s*\d|\d[\d,.]*\s*(?:INR|USD|EUR|GBP|per\s+night|per\s+person)", re.IGNORECASE)
    for query, res in price_results:
        q_cat = _infer_query_category(query)
        items = res.get("results", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
        # Filter first, then prefer items that actually contain a price snippet
        candidates = []
        for item in items:
            if not (isinstance(item, dict) and item.get("url")):
                continue
            url = str(item["url"]).strip()
            if q_cat in ("flight", "lodging"):
                if not is_host_trusted(url, q_cat):
                    continue
                is_trusted = True
            else:
                is_trusted = False
            raw_content = str(item.get("content", ""))
            m_price = _price_hint_re.search(raw_content)
            candidates.append((bool(m_price), m_price.start() if m_price else 0, url, raw_content, is_trusted))

        # Sort so results with price numbers come first (stable sort preserves search order otherwise)
        candidates.sort(key=lambda c: not c[0])

        for has_price, p_pos, url, raw_content, is_trusted in candidates[:2]:
            if has_price and p_pos > 220:
                start_w = max(0, p_pos - 100)
                truncated_content = raw_content[start_w:start_w + 300]
            else:
                truncated_content = raw_content[:300]
            host = normalize_host(url) or urlparse(url).netloc or "web"
            r_id = f"r{r_idx}"
            r_idx += 1

            ctx.source_map[r_id] = url
            ctx.web_results[url] = truncated_content
            ctx.web_results[r_id] = truncated_content

            price_items.append({
                "id": r_id,
                "host": host,
                "trusted": is_trusted,
                "content": truncated_content,
            })

    fact_pack = {
        "request": req_dict,
        "weather": weather_days,
        "places": places_list,
        "prices": price_items,
    }

    # Enforce compact token cap: estimate tokens as len(json_str) // 4
    json_str = json.dumps(fact_pack, separators=(",", ":"))
    est_tokens = len(json_str) // 4

    # If exceeding max_input_tokens, prune places and price results iteratively
    if est_tokens > max_input_tokens:
        fact_pack["places"] = fact_pack["places"][:8]
        fact_pack["prices"] = fact_pack["prices"][:12]
        json_str = json.dumps(fact_pack, separators=(",", ":"))
        est_tokens = len(json_str) // 4

    if est_tokens > max_input_tokens:
        fact_pack["places"] = fact_pack["places"][:6]
        fact_pack["prices"] = fact_pack["prices"][:8]
        json_str = json.dumps(fact_pack, separators=(",", ":"))

    return fact_pack, json_str


def map_source_ids_to_urls(
    args: Dict[str, Any],
    ctx: RunContext,
    req: Optional[TripRequest] = None,
) -> Dict[str, Any]:
    """Maps cited source_id ('r1', 'r2', ...) to full verified URLs in the submit_itinerary payload,
    aligns activity place coordinates and names from ctx.places, and aligns honest pricing fields.
    """
    out = dict(args)
    days = out.get("days", [])
    if isinstance(days, list):
        clean_days = []
        for day in days:
            if isinstance(day, dict):
                d = dict(day)
                activities = d.get("activities", [])
                if isinstance(activities, list):
                    clean_acts = []
                    for act in activities:
                        if isinstance(act, dict):
                            a = dict(act)
                            xid = str(a.get("xid") or "").strip()
                            if xid and xid in ctx.places:
                                place = ctx.places[xid]
                                a["name"] = place.get("name", a.get("name", ""))
                                a["lat"] = place.get("lat")
                                a["lon"] = place.get("lon")
                            elif not xid or not xid.startswith("UNKNOWN"):
                                act_name = str(a.get("name") or "").strip().lower()
                                matched = False
                                for pxid, pobj in ctx.places.items():
                                    pname = str(pobj.get("name") or "").strip().lower()
                                    if act_name and (act_name == pname or act_name in pname or pname in act_name):
                                        a["xid"] = pxid
                                        a["name"] = pobj.get("name")
                                        a["lat"] = pobj.get("lat")
                                        a["lon"] = pobj.get("lon")
                                        matched = True
                                        break
                                if not matched and not xid and ctx.places:
                                    first_xid = next(iter(ctx.places))
                                    pobj = ctx.places[first_xid]
                                    a["xid"] = first_xid
                                    a["name"] = pobj.get("name")
                                    a["lat"] = pobj.get("lat")
                                    a["lon"] = pobj.get("lon")
                            clean_acts.append(a)
                    d["activities"] = clean_acts

                items = d.get("items", [])
                if isinstance(items, list):
                    clean_items = []
                    for itm in items:
                        if isinstance(itm, dict):
                            it = dict(itm)
                            sid = it.get("source_id")
                            ev = it.get("evidence")
                            if isinstance(ev, dict):
                                ev = dict(ev)
                                sid = sid or ev.get("source_id") or ev.get("url")
                            if sid and str(sid).strip() in ctx.source_map:
                                real_url = ctx.source_map[str(sid).strip()]
                                if not isinstance(ev, dict):
                                    ev = {"quote": it.get("quote", "")}
                                ev["url"] = real_url
                                it["evidence"] = ev
                            elif isinstance(ev, dict) and str(ev.get("url")).strip() in ctx.source_map:
                                ev["url"] = ctx.source_map[str(ev["url"]).strip()]
                                it["evidence"] = ev

                            # Honest pricing & evidence normalization
                            if it.get("source") == "web" and isinstance(it.get("evidence"), dict):
                                ev = dict(it["evidence"])
                                quote = str(ev.get("quote") or "").strip()
                                real_url = ev.get("url")
                                stored_content = ctx.get_content(real_url) or ""
                                
                                norm_quote = collapse_whitespace(quote)
                                norm_content = collapse_whitespace(stored_content)

                                # If quote is missing or not found in stored_content, extract genuine quote from stored_content
                                if stored_content and (not quote or norm_quote not in norm_content):
                                    u_price = it.get("unit_price")
                                    p_idx = -1
                                    if u_price is not None:
                                        matches = find_price_matches(stored_content, Decimal(str(u_price)))
                                        if matches:
                                            p_idx = matches[0]["start"]

                                    if p_idx != -1:
                                        start_idx = max(0, p_idx - 30)
                                        end_idx = min(len(stored_content), p_idx + 50)
                                        quote = stored_content[start_idx:end_idx].strip()
                                        ev["quote"] = quote
                                    elif not quote:
                                        quote = stored_content[:80].strip()
                                        ev["quote"] = quote
                                elif not quote:
                                    ev["quote"] = ""

                                # Enforce honest pricing constraints:
                                # 1. price_basis can be "specific_dates" only if quote has date in range and no indicative words
                                if it.get("price_basis") == "specific_dates" and req is not None:
                                    if INDICATIVE_TERMS_REGEX.search(quote) or not quote_contains_date_in_range(quote, req.start_date, req.end_date):
                                        it["price_basis"] = "lowest_any_date"
                                elif not it.get("price_basis"):
                                    it["price_basis"] = "lowest_any_date"

                                # 2. trip_type: "round_trip" requires "round trip"/"return"; "one_way" requires "one way"
                                if it.get("category") == "flight":
                                    tt = it.get("trip_type")
                                    if tt == "round_trip" and not ROUND_TRIP_REGEX.search(quote):
                                        it["trip_type"] = "unknown"
                                    elif tt == "one_way" and not ONE_WAY_REGEX.search(quote):
                                        it["trip_type"] = "unknown"
                                    elif not tt:
                                        it["trip_type"] = "unknown"

                                # 3. per_traveler: True only if quote contains "per person", "per traveler", or "per adult"
                                if it.get("per_traveler") and not PER_TRAVELER_REGEX.search(quote):
                                    it["per_traveler"] = False

                                it["evidence"] = ev
                                cat_str = str(it.get("category") or "").strip().lower()
                                it["source_host"] = normalize_host(real_url) if real_url else None
                                it["source_trusted"] = (
                                    is_host_trusted(real_url, cat_str)
                                    if (real_url and cat_str in ("flight", "lodging"))
                                    else False
                                )
                            else:
                                it["source_host"] = None
                                it["source_trusted"] = False

                            clean_items.append(it)
                    d["items"] = clean_items
                clean_days.append(d)
        out["days"] = clean_days
    return out


def _ensure_usd_rates(itinerary: Itinerary, ctx: RunContext, current_rates: Dict[str, Decimal]) -> None:
    """Populates ctx.usd_rates for all non-USD currencies in the itinerary using real exchange rates."""
    base_curr = itinerary.currency.strip().upper()
    if base_curr == "USD":
        for k, v in current_rates.items():
            if k.upper() != "USD" and k.upper() not in ctx.usd_rates:
                ctx.usd_rates[k.upper()] = Decimal(str(v))

    needed = set()
    for d in itinerary.days:
        for itm in d.items:
            c = itm.currency.strip().upper()
            if c != "USD" and c not in ctx.usd_rates:
                needed.add(c)

    for c in sorted(needed):
        try:
            res = get_exchange_rates(base=c, symbols="USD")
            if isinstance(res, dict) and "error" not in res:
                usd_val = res.get("rates", {}).get("USD")
                if usd_val is not None:
                    ctx.usd_rates[c] = Decimal(str(usd_val))
        except Exception:
            pass


def _validate_and_check(
    args: Dict[str, Any],
    req: TripRequest,
    ctx: RunContext,
    fx_rates: Dict[str, Decimal],
    allow_llm_estimates: bool,
    demote_rejected: bool = False,
) -> Tuple[Optional[Itinerary], Optional[Any], Optional[Dict[str, Any]], List[str], bool, Decimal]:
    """Validates places, evidence quotes, plausibility, and evaluates budget math.
    When demote_rejected=True (after final attempt), rejected items are moved to unpriced
    with their specific rejection reasons instead of failing the run.
    Returns: (itinerary_obj, verdict, summary, error_strings, is_over_budget, over_by)
    """
    mapped_args = map_source_ids_to_urls(args, ctx, req=req)
    normalized_args = _normalize_submit_args(mapped_args)

    try:
        itinerary = Itinerary.model_validate(normalized_args)
    except Exception as val_err:
        return None, None, None, [f"Schema validation error: {str(val_err)[:150]}"], False, Decimal("0.00")

    # Fetch FX rates before plausibility checks so USD conversion uses real rates
    current_rates = dict(fx_rates)
    try:
        itin_rates = get_rates(itinerary)
        if isinstance(itin_rates, dict) and "error" not in itin_rates:
            current_rates.update(itin_rates)
    except Exception:
        pass
    _ensure_usd_rates(itinerary, ctx, current_rates)

    errors: List[str] = []

    # 1. Verify scheduled activities against OpenTripMap places in ctx
    for d in itinerary.days:
        kept_acts = []
        for act in d.activities:
            act_errs = verify_activity(act, ctx)
            if act_errs:
                if not demote_rejected:
                    errors.extend(act_errs)
            else:
                kept_acts.append(act)
        if demote_rejected:
            d.activities = kept_acts

    # 2. Verify evidence quotes, semantics, and plausibility
    for d in itinerary.days:
        kept_items = []
        for itm in d.items:
            if itm.unit_price <= Decimal("0") and (itm.category.value if hasattr(itm.category, "value") else str(itm.category)) in ("flight", "lodging", "food", "transport"):
                cat_v = itm.category.value if hasattr(itm.category, "value") else str(itm.category)
                reason = "no trusted-source price found" if cat_v in ("flight", "lodging") else "Price not found in search results"
                itinerary.unpriced.append(Unpriced(name=itm.name, category=itm.category, reason=reason))
                continue

            if itm.source == "llm_estimate" and not allow_llm_estimates:
                reason = f"Item '{itm.name}' uses source='llm_estimate', but estimates are disabled."
                if demote_rejected:
                    itinerary.unpriced.append(Unpriced(name=itm.name, category=itm.category, reason=reason))
                else:
                    errors.append(reason)
                    kept_items.append(itm)
                continue

            if itm.source == "web":
                item_errs = verify_evidence(itm, ctx, trip_start=req.start_date, trip_end=req.end_date)
                if item_errs:
                    if demote_rejected:
                        itinerary.unpriced.append(
                            Unpriced(name=itm.name, category=itm.category, reason="; ".join(item_errs))
                        )
                    else:
                        errors.extend(item_errs)
                        kept_items.append(itm)
                    continue

                # Check if plausibility cannot be checked due to missing coords/rates -> do NOT guess
                _, plaus_unpriced_reason = check_plausibility(itm, ctx)
                if plaus_unpriced_reason:
                    itinerary.unpriced.append(
                        Unpriced(name=itm.name, category=itm.category, reason=plaus_unpriced_reason)
                    )
                    continue

            kept_items.append(itm)
        d.items = kept_items

    if errors and not demote_rejected:
        return itinerary, None, None, errors[:5], False, Decimal("0.00")

    # 3. Budget checks and summaries
    summary_res = summarize(itinerary, current_rates, req.travelers)
    summary = summary_res._asdict() if hasattr(summary_res, "_asdict") else summary_res
    verdict = check_budget(summary_res.total, req.budget)
    is_over = not verdict.within_budget
    over_by = verdict.over_by

    return itinerary, verdict, summary, [], is_over, over_by


def run_agent(
    req: Union[TripRequest, Dict[str, Any]],
    llm_chat: Any = None,
    max_steps: Optional[int] = None,
    max_replans: Optional[int] = None,
    allow_llm_estimates: Optional[bool] = None,
    initial_messages: Optional[List[Any]] = None,
    run_context: Optional[RunContext] = None,
    model: Optional[str] = None,
) -> Generator[Dict[str, Any], None, None]:
    """Synchronous, code-orchestrated short pipeline fitting Groq's free tier limits.
    - Research in parallel with ThreadPoolExecutor (geocode, weather, places, at most 5 price searches).
    - Compact Fact Pack JSON under GROQ_MAX_INPUT_TOKENS.
    - At most MAX_LLM_CALLS (default 3) per run.
    - TokenGovernor tracks sliding 60-second usage and fails over before calls exceed 85% TPM limit.
    - Stateless LLM chain calls (Groq -> Gemini).
    """
    if isinstance(req, dict):
        req = TripRequest.model_validate(req)

    ctx = run_context if run_context is not None else RunContext()
    ctx.trip_start = req.start_date
    ctx.trip_end = req.end_date

    max_calls = int(getattr(Config, "MAX_LLM_CALLS", 3))
    estimates_allowed = bool(
        allow_llm_estimates if allow_llm_estimates is not None else getattr(Config, "ALLOW_LLM_ESTIMATES", True)
    )
    max_tokens = int(getattr(Config, "LLM_MAX_OUTPUT_TOKENS", 2500))
    fact_pack_token_cap = int(getattr(Config, "GROQ_MAX_INPUT_TOKENS", 4000))

    gemini_tools = get_gemini_submit_tool()
    groq_tools = get_groq_submit_tool()

    req_id = getattr(req, "id", None) or uuid.uuid4().hex[:8]

    # Pre-fetch base FX state
    fx_rates: Dict[str, Decimal] = {req.currency: Decimal("1.00")}

    # =========================================================================
    # STAGE 1: RESEARCH (Code, no LLM, in parallel with ThreadPoolExecutor)
    # =========================================================================
    research_queries = build_research_queries(req)

    # Emit tool_start events for live SSE trace
    yield _format_event("tool_start", {
        "tool": "get_weather",
        "name": "get_weather",
        "args": {"city": req.destination, "start_date": req.start_date.isoformat(), "end_date": req.end_date.isoformat()},
        "stage": "Collecting live data",
    })
    yield _format_event("tool_start", {
        "tool": "search_places",
        "name": "search_places",
        "args": {"city": req.destination, "interests": req.interests},
        "stage": "Collecting live data",
    })
    for q in research_queries:
        yield _format_event("tool_start", {
            "tool": "search_prices",
            "name": "search_prices",
            "args": {"query": q},
            "stage": "Searching prices",
        })

    # Execute parallel research via ThreadPoolExecutor
    need_origin_geocode = (
        ctx.origin_coords is None
        and req.origin.strip().lower() != req.destination.strip().lower()
    )
    with ThreadPoolExecutor(max_workers=8) as executor:
        fut_weather = executor.submit(
            dispatch,
            "get_weather",
            {
                "city": req.destination,
                "start_date": req.start_date.isoformat(),
                "end_date": req.end_date.isoformat(),
            },
        )
        fut_places = executor.submit(
            dispatch,
            "search_places",
            {
                "city": req.destination,
                "interests": req.interests,
            },
        )
        fut_orig_geo = executor.submit(geocode_city, req.origin) if need_origin_geocode else None
        price_futs = []
        for q in research_queries:
            q_cat = _infer_query_category(q)
            sp_args: Dict[str, Any] = {"query": q}
            if q_cat in ("flight", "lodging"):
                sp_args["include_domains"] = get_trusted_domains(q_cat)
                sp_args["trusted_category"] = q_cat
            price_futs.append((q, executor.submit(dispatch, "search_prices", sp_args)))

        weather_res = fut_weather.result()
        places_res = fut_places.result()
        orig_geo_res = fut_orig_geo.result() if fut_orig_geo is not None else None
        price_results = [(q, fut.result()) for q, fut in price_futs]

    # Store geocoded coordinates in RunContext without guessing
    if ctx.destination_coords is None and isinstance(weather_res, dict):
        w_lat = weather_res.get("latitude")
        w_lon = weather_res.get("longitude")
        if w_lat is not None and w_lon is not None and "note" not in weather_res:
            ctx.destination_coords = (float(w_lat), float(w_lon))
    if ctx.destination_coords is None:
        dest_geo = geocode_city(req.destination)
        if dest_geo is not None:
            ctx.destination_coords = dest_geo
    if ctx.origin_coords is None:
        if req.origin.strip().lower() == req.destination.strip().lower():
            ctx.origin_coords = ctx.destination_coords
        elif orig_geo_res is not None:
            ctx.origin_coords = orig_geo_res

    # Emit tool_end events
    yield _format_event("tool_end", {"tool": "get_weather", "name": "get_weather", "result": weather_res})
    yield _format_event("tool_end", {"tool": "search_places", "name": "search_places", "result": places_res})
    for q, res in price_results:
        yield _format_event("tool_end", {"tool": "search_prices", "name": "search_prices", "result": res})

    ctx.record_tool_result("get_weather", weather_res)
    ctx.record_tool_result("search_places", places_res)

    # =========================================================================
    # STAGE 2: FACT PACK (Code)
    # =========================================================================
    fact_pack, fact_pack_json = build_fact_pack(
        req=req,
        weather_res=weather_res,
        places_res=places_res,
        price_results=price_results,
        ctx=ctx,
        max_input_tokens=fact_pack_token_cap,
    )

    # =========================================================================
    # STAGE 3: SYNTHESIS (LLM Call 1)
    # =========================================================================
    total_llm_calls = 0
    all_call_records: List[Dict[str, Any]] = []
    any_failover = False
    active_model_name = "initial"

    yield _format_event("tool_start", {
        "tool": "submit_itinerary",
        "name": "submit_itinerary",
        "args": {"fact_pack_tokens": len(fact_pack_json) // 4},
        "stage": f"Drafting itinerary ({active_model_name})",
    })

    synthesis_user_prompt = build_fact_pack_user_prompt(fact_pack_json)

    def _do_llm_call(
        prompt_text: str,
        nudge: Optional[str] = None,
        max_out_override: Optional[int] = None,
    ) -> Tuple[LLMResponse, bool, List[Dict[str, Any]]]:
        nonlocal total_llm_calls, any_failover, all_call_records
        total_llm_calls += 1
        if llm_chat is not None:
            # Test or custom wrapper override
            resp = llm_chat(
                system_instruction=SYNTHESIS_SYSTEM_PROMPT,
                prompt=prompt_text,
                gemini_tools=gemini_tools,
                groq_tools=groq_tools,
            )
            # Normalize into LLMResponse if mock returned dict/tuple
            if isinstance(resp, tuple):
                r_obj, f_over, recs = resp
            elif isinstance(resp, LLMResponse):
                r_obj, f_over, recs = resp, False, [{"model": resp.model, "tokens": resp.total_tokens, "seconds": resp.duration_seconds}]
            elif hasattr(resp, "candidates") or hasattr(resp, "choices"):
                # Raw API response mock
                tool_args = getattr(resp, "tool_args", None)
                if tool_args is None:
                    tool_args = {}
                    if hasattr(resp, "candidates") and resp.candidates:
                        cand = resp.candidates[0]
                        if cand.content and cand.content.parts:
                            for part in cand.content.parts:
                                if getattr(part, "function_call", None):
                                    fc_args = part.function_call.args
                                    tool_args = json.loads(fc_args) if isinstance(fc_args, str) else dict(fc_args)
                                    break
                    elif hasattr(resp, "choices") and resp.choices:
                        msg = resp.choices[0].message
                        if getattr(msg, "tool_calls", None) and msg.tool_calls:
                            tc = msg.tool_calls[0]
                            fc_args = getattr(tc.function, "arguments", {})
                            tool_args = json.loads(fc_args) if isinstance(fc_args, str) else dict(fc_args)
                r_obj = LLMResponse(provider="mock", model="mock", tool_args=tool_args)
                f_over = False
                recs = [{"model": "mock", "tokens": 50, "seconds": 0.1}]
            else:
                r_obj = resp
                f_over = False
                recs = []
            if f_over:
                any_failover = True
            all_call_records.extend(recs)
            return r_obj, f_over, recs

        resp, f_over, recs = execute_chain_call(
            system_instruction=SYNTHESIS_SYSTEM_PROMPT,
            prompt=prompt_text,
            gemini_tools=gemini_tools,
            groq_tools=groq_tools,
            corrective_nudge=nudge,
            max_output_override=max_out_override,
        )
        if f_over:
            any_failover = True
        all_call_records.extend(recs)
        return resp, f_over, recs

    try:
        response, failover, call_recs = _do_llm_call(synthesis_user_prompt)
        last_provider = response.provider
        last_model = response.model
    except Exception as exc:
        logger.error("Synthesis LLM call failed: %s", exc)
        yield _format_event("error", {
            "message": f"The AI service is busy or unavailable. Please retry. (request_id: {req_id})",
            "request_id": req_id,
            "stage": "Trace failed",
        })
        return

    current_args = response.tool_args or {}
    previous_output_str = json.dumps(current_args, default=str)

    # =========================================================================
    # STAGE 4: VERIFY + BUDGET (Code)
    # =========================================================================
    best_verified_plan: Optional[Itinerary] = None
    best_summary: Optional[Dict[str, Any]] = None
    best_verdict: Optional[Any] = None
    best_cost: Decimal = Decimal("999999999.00")

    itin, verdict, summary, errors, is_over, over_by = _validate_and_check(
        current_args, req, ctx, fx_rates, estimates_allowed
    )

    if itin is not None and not errors:
        best_verified_plan = itin
        best_summary = summary
        best_verdict = verdict
        best_cost = Decimal(str(summary.get("total", "999999999.00")))

    # =========================================================================
    # STAGE 5: REPAIR (If validation failure and calls remain)
    # =========================================================================
    if errors and total_llm_calls < max_calls:
        logger.info("Validation errors found (%d): %s. Executing REPAIR call (%d/%d)...", len(errors), errors, total_llm_calls + 1, max_calls)
        compact_prev = json.dumps(current_args, separators=(",", ":"), default=str)
        repair_prompt = build_repair_prompt(compact_prev, errors)
        try:
            resp_repair, _, _ = _do_llm_call(repair_prompt, max_out_override=1800)
            last_provider = resp_repair.provider
            last_model = resp_repair.model
            logger.info("Repair response: tool_name=%s, has_tool_args=%s", resp_repair.tool_name, resp_repair.tool_args is not None)
            if resp_repair.tool_args:
                current_args = resp_repair.tool_args
                previous_output_str = json.dumps(current_args, separators=(",", ":"), default=str)
                itin, verdict, summary, errors, is_over, over_by = _validate_and_check(
                    current_args, req, ctx, fx_rates, estimates_allowed
                )
                logger.info("After repair validation: errors=%s", errors)
                if itin is not None and not errors:
                    cost_val = Decimal(str(summary.get("total", "999999999.00")))
                    if cost_val < best_cost:
                        best_verified_plan = itin
                        best_summary = summary
                        best_verdict = verdict
                        best_cost = cost_val
        except Exception as repair_err:
            logger.warning("Repair LLM call failed: %s", repair_err)

    # If still rejected after final attempt, demote rejected items to unpriced with specific reasons
    if best_verified_plan is None and current_args:
        itin, verdict, summary, demote_errs, is_over, over_by = _validate_and_check(
            current_args, req, ctx, fx_rates, estimates_allowed, demote_rejected=True
        )
        if itin is not None and not demote_errs:
            best_verified_plan = itin
            best_summary = summary
            best_verdict = verdict
            best_cost = Decimal(str(summary.get("total", "999999999.00")))
            errors = []

    # =========================================================================
    # STAGE 6: OVER BUDGET (If over budget and calls remain)
    # =========================================================================
    replan_count = 0
    if is_over and not errors and total_llm_calls < max_calls:
        replan_count += 1
        logger.info("Plan is over budget by %s. Executing REVISION call (%d/%d)...", over_by, total_llm_calls + 1, max_calls)
        yield _format_event("replan", {
            "replan_count": replan_count,
            "over_by": over_by,
            "instruction": "Revising for budget",
            "stage": "Revising for budget",
        })

        # Run up to 2 extra searches for cheaper options
        extra_queries = [
            f"cheap budget lodging hostel in {req.destination} price",
            f"free top attractions things to do in {req.destination}",
        ]
        cheaper_items = []
        r_extra_idx = len(ctx.source_map) + 1
        with ThreadPoolExecutor(max_workers=2) as executor:
            e_futs = []
            for eq in extra_queries:
                eq_cat = _infer_query_category(eq)
                sp_args: Dict[str, Any] = {"query": eq}
                if eq_cat in ("flight", "lodging"):
                    sp_args["include_domains"] = get_trusted_domains(eq_cat)
                    sp_args["trusted_category"] = eq_cat
                e_futs.append((eq, executor.submit(dispatch, "search_prices", sp_args)))
            for eq, fut in e_futs:
                yield _format_event("tool_start", {"tool": "search_prices", "name": "search_prices", "args": {"query": eq}, "stage": "Searching prices"})
                e_res = fut.result()
                yield _format_event("tool_end", {"tool": "search_prices", "name": "search_prices", "result": e_res})
                e_items = e_res.get("results", []) if isinstance(e_res, dict) else (e_res if isinstance(e_res, list) else [])
                eq_cat = _infer_query_category(eq)
                for e_item in e_items:
                    if len([c for c in cheaper_items if True]) >= 6:
                        break
                    if isinstance(e_item, dict) and e_item.get("url"):
                        e_url = str(e_item["url"]).strip()
                        if eq_cat in ("flight", "lodging") and not is_host_trusted(e_url, eq_cat):
                            continue
                        e_trunc = str(e_item.get("content", ""))[:300]
                        e_id = f"r{r_extra_idx}"
                        r_extra_idx += 1
                        ctx.source_map[e_id] = e_url
                        ctx.web_results[e_url] = e_trunc
                        ctx.web_results[e_id] = e_trunc
                        cheaper_items.append({
                            "id": e_id,
                            "host": normalize_host(e_url) or urlparse(e_url).netloc,
                            "trusted": eq_cat in ("flight", "lodging"),
                            "content": e_trunc,
                        })

        # Format revision guidance
        by_category = summary.get("by_category", {}) if summary else {}
        largest_cat = max(by_category.keys(), key=lambda k: Decimal(str(by_category[k])), default="lodging") if by_category else "lodging"
        levers_text = f"Reduce expenditure on {largest_cat} by switching to cheaper verified lodging/activities or free sightseeing, but keep flights and lodging."

        revision_prompt = build_revision_prompt(
            previous_output=previous_output_str,
            totals_by_category=by_category,
            largest_category=largest_cat,
            levers_text=levers_text,
            new_results_json=json.dumps(cheaper_items, separators=(",", ":")),
        )

        try:
            resp_rev, _, _ = _do_llm_call(revision_prompt, max_out_override=1800)
            last_provider = resp_rev.provider
            last_model = resp_rev.model
            if resp_rev.tool_args:
                rev_args = resp_rev.tool_args
                rev_itin, rev_verdict, rev_summary, rev_errors, rev_is_over, rev_over_by = _validate_and_check(
                    rev_args, req, ctx, fx_rates, estimates_allowed
                )
                if rev_itin is not None and not rev_errors:
                    rev_cost = Decimal(str(rev_summary.get("total", "999999999.00")))
                    if rev_cost < best_cost:
                        best_verified_plan = rev_itin
                        best_summary = rev_summary
                        best_verdict = rev_verdict
                        best_cost = rev_cost
                        is_over = rev_is_over
                        over_by = rev_over_by
        except Exception as rev_err:
            logger.warning("Revision LLM call failed: %s", rev_err)

    # =========================================================================
    # STAGE 7: FINAL OUTPUT
    # =========================================================================
    yield _format_event("tool_end", {
        "tool": "submit_itinerary",
        "name": "submit_itinerary",
        "result": {"ok": best_verified_plan is not None, "over_budget": is_over},
    })

    if best_verified_plan is not None:
        served_by_meta = {
            "provider": last_provider,
            "model": last_model,
            "failover": any_failover,
            "calls": all_call_records,
        }
        best_verified_plan.served_by = served_by_meta

        messages_out = list(initial_messages or [])
        if not messages_out:
            messages_out = [
                {"role": "user", "content": synthesis_user_prompt},
                {"role": "assistant", "content": f"Itinerary generated for {req.destination}."},
            ]

        final_data = {
            "itinerary": best_verified_plan,
            "summary": best_summary,
            "verdict": best_verdict,
            "over_budget": bool(is_over),
            "served_by": served_by_meta,
            "model_used": f"{last_provider}:{last_model}",
            "messages": messages_out,
        }
        yield _format_event("final", final_data)
        return

    # If no plan could be verified after MAX_LLM_CALLS
    yield _format_event("error", {
        "message": f"The AI service is busy or unavailable. Please retry. (request_id: {req_id})",
        "request_id": req_id,
        "stage": "Trace failed",
    })
