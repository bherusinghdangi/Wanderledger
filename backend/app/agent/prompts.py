from typing import Any, Dict, List, Union
from ..schemas.trip_request import TripRequest

SYNTHESIS_SYSTEM_PROMPT = """You are WanderLedger's Itinerary Synthesis Engine.
Your mission is to call submit_itinerary using ONLY the supplied Fact Pack.

STRICT CONSTRAINTS:
1. OUTPUT LIMITS:
   - At most 4 items per day.
   - At most 3 activities per day.
   - Item and activity names under 50 characters.
   - Evidence quote under 120 characters.
   - Lodging is ONE item on Day 1 with quantity = total nights. Never repeat lodging items on other days.
   - Flight is ONE item on Day 1 (if origin != destination).
   - Food is ONE item on Day 1 with quantity = total days (if one source supports it) or at most one item per day.
   - Local transport is ONE item on Day 1 with quantity = total days (or 1 pass).
   - When trip days > 5, GROUP items on Day 1: 1 flight, 1 lodging total (quantity=nights), 1 food total (quantity=days), 1 transport total. Days 2+ only need activities and any specific paid activity tickets.
   - Put unverified or unpriced activities into top-level `unpriced` array (only for required or paid items without price).
2. REAL DATA & HONEST PRICING:
   - Every activity MUST have an `xid` chosen directly from the Fact Pack `places` list. Never invent activities without an xid.
   - For priced items (source="web"), cite `source_id` matching an id in the Fact Pack (e.g. "r1").
   - Flights and lodging MUST ONLY cite Fact Pack price results with `trusted: true`.
   - `quote`: exact contiguous text substring from that result's content containing the whole unit_price token (never a substring like 75 from 7,500). Max 120 chars.
   - Never pick numbers from fees, discounts, cashback, coupons, promos, offers, deposits, or refunds.
   - For flights and lodging, the quote MUST contain a currency symbol/code matching `currency` (e.g. ₹/INR, $/USD, €/EUR, £/GBP).
   - If no plausible, non-discount, currency-marked quote from a `trusted: true` source exists for a flight or lodging item, put it in `unpriced` with reason `"no trusted-source price found"` instead of guessing.
   - NEVER output `unit_price: 0` or `source: "llm_estimate"` when a price is missing — move any unpriced flight, lodging, food, or transport item to `unpriced`.
   - `price_basis`: set to "lowest_any_date", "typical", or "unknown" unless quote explicitly states a date in the trip date range without words like "from", "starting", "cheapest".
   - `trip_type` (flights only): respect `request.trip_type` (`round_trip` or `one_way`) when choosing the flight quote and fare; set `trip_type` to "round_trip" ONLY if quote contains "round trip", "round-trip", or "return"; "one_way" ONLY if "one way" or "one-way"; otherwise ALWAYS set to "unknown".
   - `per_traveler`: true ONLY if quote has "per person", "per traveler", or "per adult". Otherwise ALWAYS false.
3. NO ARITHMETIC & EXACT MATCH:
   - Set unit_price to the exact number/digits that appear in the quote (e.g. if quote says "INR 81.468", set unit_price=81468 and currency="INR"). Never calculate totals or convert foreign currencies.
4. CALL submit_itinerary:
   - You MUST call submit_itinerary now with your complete plan.
"""

SYSTEM_PROMPT = SYNTHESIS_SYSTEM_PROMPT


def build_system_prompt() -> str:
    """Returns the agent system prompt."""
    return SYNTHESIS_SYSTEM_PROMPT.strip()


def build_fact_pack_user_prompt(fact_pack_json: str) -> str:
    """Formats the compact fact pack into the user prompt."""
    return f"""Synthesize a complete verified travel itinerary by calling submit_itinerary.

FACT PACK:
{fact_pack_json}
"""


def build_repair_prompt(previous_output: str, compact_errors: List[str]) -> str:
    """Formats compact errors into a concise repair prompt."""
    err_text = "\n".join(f"- {e}" for e in compact_errors[:5])
    return f"""The previous itinerary had validation errors:
{err_text}

Previous submission:
{previous_output}

Please fix these exact errors and call submit_itinerary again with the corrected itinerary. Keep all outputs short (under 50 chars for names, under 120 chars for quotes)."""


def build_revision_prompt(
    previous_output: str,
    totals_by_category: Dict[str, Any],
    largest_category: str,
    levers_text: str,
    new_results_json: str,
) -> str:
    """Formats an over-budget revision prompt with cheaper alternatives."""
    return f"""The itinerary is over budget.
Category totals: {totals_by_category}
Largest expense category: {largest_category}
Guidance to reduce costs: {levers_text}

Cheaper alternative results:
{new_results_json}

Please revise the itinerary to reduce costs while keeping the flight and lodging (switch to cheaper cited options, remove expensive paid activities, or use free places). Call submit_itinerary with your revised plan."""


def build_user_prompt(req: Union[TripRequest, dict]) -> str:
    """Formats user request (kept for backwards compatibility)."""
    if isinstance(req, dict):
        req = TripRequest.model_validate(req)
    interests_str = ", ".join(req.interests) if req.interests else "General sightseeing"
    return f"""Please create a travel itinerary for the following request:
- Origin: {req.origin}
- Destination: {req.destination}
- Dates: {req.start_date} to {req.end_date}
- Budget: {req.budget} {req.currency}
- Travelers: {req.travelers}
- Style: {req.style}
- Interests: {interests_str}
"""
