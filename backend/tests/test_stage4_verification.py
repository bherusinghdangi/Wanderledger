from decimal import Decimal
import pytest
from app.agent.verification import (
    RunContext,
    verify_evidence,
    verify_activity,
    match_price_in_quote,
)
from app.schemas.itinerary import (
    Activity,
    Category,
    CostItem,
    Evidence,
)


@pytest.fixture
def sample_context():
    """Populates a RunContext with tool results from search_places and search_prices."""
    ctx = RunContext()

    # Record search_places result
    ctx.record_tool_result("search_places", {
        "places": [
            {
                "xid": "X1001",
                "name": "Eiffel Tower",
                "lat": 48.8584,
                "lon": 2.2945,
                "kinds": "architecture,tower",
            },
            {
                "xid": "X1002",
                "name": "Louvre Museum",
                "lat": 48.8606,
                "lon": 2.3376,
                "kinds": "museum",
            },
        ]
    })

    # Record search_prices result
    ctx.record_tool_result("search_prices", [
        {
            "title": "Hotel Paris Deals",
            "url": "https://www.booking.com/paris-center",
            "content": (
                "Welcome to Hotel Paris Center! Standard double rooms are available for "
                "$1,299.00 for the full package, or European rate of 1.299,00 EUR. "
                "Discounted weekend stay is 1299 USD total."
            ),
        },
        {
            "title": "Louvre Tickets",
            "url": "https://tickets.example.com/louvre",
            "content": "General admission tickets are 22.00 EUR per adult. Advance reservation required.",
        },
    ])

    return ctx


# ==================== EVIDENCE VERIFICATION TESTS ====================

def test_quote_not_in_results(sample_context):
    # URL was returned, price digits are in quote, but quote text is not in the result content
    item = CostItem(
        name="Hotel Paris Center",
        category=Category.LODGING,
        unit_price=Decimal("1299.00"),
        quantity=Decimal("1"),
        unit_label="package",
        per_traveler=False,
        currency="USD",
        source="web",
        evidence=Evidence(
            url="https://www.booking.com/paris-center",
            quote="Fabricated quote with price 1299 but text not in content",
        ),
    )

    failures = verify_evidence(item, sample_context)
    assert len(failures) == 1
    assert "evidence quote was not found in content" in failures[0]


def test_url_not_returned(sample_context):
    # URL was never returned by search_prices in this run
    item = CostItem(
        name="Random Hotel",
        category=Category.LODGING,
        unit_price=Decimal("200.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=False,
        currency="USD",
        source="web",
        evidence=Evidence(
            url="https://unverified-source.com/hotel",
            quote="200 USD per night",
        ),
    )

    failures = verify_evidence(item, sample_context)
    assert any("was not returned by search_prices in this run" in f for f in failures)


def test_digits_not_in_quote(sample_context):
    # URL and quote exist in content, but the digits of unit_price do not appear in the quote
    item = CostItem(
        name="Louvre Museum",
        category=Category.ACTIVITY,
        unit_price=Decimal("45.00"),  # Actual ticket in quote is 22.00
        quantity=Decimal("1"),
        unit_label="ticket",
        per_traveler=True,
        currency="EUR",
        source="web",
        evidence=Evidence(
            url="https://tickets.example.com/louvre",
            quote="General admission tickets are 22.00 EUR per adult.",
        ),
    )

    failures = verify_evidence(item, sample_context)
    assert len(failures) == 1
    assert "Unit price 45.00 was not found in evidence quote" in failures[0]


def test_each_separator_variant():
    # Test price digits matching for each separator variant against target 1299
    target_price = Decimal("1299.00")

    # Variant 1: 1,299.00 (comma thousands, period decimal)
    assert match_price_in_quote("Price is $1,299.00 per package", target_price)

    # Variant 2: 1.299,00 (period thousands, comma decimal)
    assert match_price_in_quote("Tarif: 1.299,00 EUR par séjour", target_price)

    # Variant 3: 1299 (plain digits)
    assert match_price_in_quote("Rate: 1299 USD all inclusive", target_price)

    # Variant 4: 1,299 (comma thousands)
    assert match_price_in_quote("Total: 1,299 dollars", target_price)

    # Variant 5: 1.299 (period thousands)
    assert match_price_in_quote("Total: 1.299 euros", target_price)


def test_whitespace_and_case_variants(sample_context):
    # Content has uppercase and newlines; quote has lowercase and single spaces
    item = CostItem(
        name="Hotel Paris Center",
        category=Category.LODGING,
        unit_price=Decimal("1299.00"),
        quantity=Decimal("1"),
        unit_label="stay",
        per_traveler=False,
        currency="USD",
        source="web",
        evidence=Evidence(
            url="https://www.booking.com/paris-center",
            quote="standard double rooms are available for $1,299.00 for the full package",
        ),
    )

    failures = verify_evidence(item, sample_context)
    assert failures == []  # Successfully verified despite case and spacing differences


def test_llm_estimate_items_skipping_evidence(sample_context):
    # Items with source='llm_estimate' skip evidence verification
    estimate_item = CostItem(
        name="Estimated Croissant & Coffee",
        category=Category.FOOD,
        unit_price=Decimal("6.50"),
        quantity=Decimal("2"),
        unit_label="meals",
        per_traveler=False,
        currency="EUR",
        source="llm_estimate",
        evidence=None,
    )

    failures = verify_evidence(estimate_item, sample_context)
    assert failures == []


# ==================== ACTIVITY VERIFICATION TESTS ====================

def test_activity_unknown_xid(sample_context):
    # xid was never returned by search_places in this run
    act = Activity(
        slot="morning",
        name="Eiffel Tower",
        xid="UNKNOWN_9999",
        lat=48.8584,
        lon=2.2945,
    )

    failures = verify_activity(act, sample_context)
    assert len(failures) == 1
    assert "has unknown xid 'UNKNOWN_9999'" in failures[0]


def test_activity_mismatched_coordinates(sample_context):
    # Valid xid, but coordinates differ from search_places results
    act = Activity(
        slot="morning",
        name="Eiffel Tower",
        xid="X1001",
        lat=40.7128,  # NYC latitude instead of Paris 48.8584
        lon=-74.0060,
    )

    failures = verify_activity(act, sample_context)
    assert len(failures) == 2
    assert any("latitude 40.7128 does not match place latitude 48.8584" in f for f in failures)
    assert any("longitude -74.006 does not match place longitude 2.2945" in f for f in failures)


def test_activity_mismatched_name(sample_context):
    # Valid xid and coords, but name was modified/invented
    act = Activity(
        slot="afternoon",
        name="Imaginary Palace",
        xid="X1002",
        lat=48.8606,
        lon=2.3376,
    )

    failures = verify_activity(act, sample_context)
    assert len(failures) == 1
    assert "Activity name 'Imaginary Palace' does not match place name 'Louvre Museum'" in failures[0]


def test_activity_successful_verification(sample_context):
    # Exact match with place returned by search_places
    act = Activity(
        slot="morning",
        name="Eiffel Tower",
        xid="X1001",
        lat=48.8584,
        lon=2.2945,
    )

    failures = verify_activity(act, sample_context)
    assert failures == []


def test_glued_currency_text_in_quote():
    # Live search snippets often lack whitespace around amounts (e.g. '₹78,295checked', '499USD')
    assert match_price_in_quote("1 – 8 Dec 2026 ₹78,295checked 15h ago", Decimal("78295"))
    assert match_price_in_quote("Round-trip fare 499USD nonstop", Decimal("499.00"))
    # Partial digit substrings must still fail
    assert not match_price_in_quote("Fare 1499USD", Decimal("499"))


# ==================== HONEST PRICE LABEL & VERIFICATION TESTS ====================

@pytest.fixture
def price_rules_context():
    """Mock context populated with mock pricing snippets for price rules."""
    ctx = RunContext(trip_start="2026-12-03", trip_end="2026-12-12")
    ctx.record_tool_result("search_prices", [
        {
            "url": "https://us.trip.com/paris",
            "content": (
                "Flights starting from $450 lowest fare seen. "
                "Non-stop round trip flight departing Dec 5 is $600 per traveler. "
                "One-way return fare is $300 per person. "
                "Typical average fare is $550 across all airlines. "
                "December 25 winter flight is $700 per adult."
            ),
        },
        {
            "url": "https://www.booking.com/paris",
            "content": (
                "Hotel rooms from $120. "
                "Confirmed booking for Dec 4 to Dec 8: $200 per night per person. "
                "Standard room rate is $180 per night total package."
            ),
        },
    ])
    return ctx


@pytest.mark.parametrize("word", ["from", "starting", "cheapest", "lowest", "average", "typical"])
def test_price_basis_indicative_words_rejected_for_specific_dates(word):
    """If quote contains indicative terms, price_basis CANNOT be 'specific_dates'."""
    quote_text = f"Fares {word} $350 for travel on Dec 5"
    ctx = RunContext(trip_start="2026-12-03", trip_end="2026-12-12")
    ctx.record_tool_result("search_prices", [{"url": "https://test.com", "content": quote_text}])

    item = CostItem(
        name="Indicative flight",
        category=Category.FLIGHT,
        unit_price=Decimal("350.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="specific_dates",  # INVALID with indicative word
        evidence=Evidence(url="https://test.com", quote=quote_text),
    )
    failures = verify_evidence(item, ctx)
    assert any("contains indicative wording" in f for f in failures)


def test_price_basis_indicative_words_accepted_for_non_specific_dates(price_rules_context):
    """If quote contains indicative terms and price_basis is 'lowest_any_date' or 'typical', it accepts."""
    item = CostItem(
        name="Paris Flight lowest",
        category=Category.FLIGHT,
        unit_price=Decimal("450.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="Flights starting from $450 lowest fare seen.",
        ),
    )
    failures = verify_evidence(item, price_rules_context)
    assert failures == []


def test_price_basis_specific_dates_requires_date_in_range(price_rules_context):
    """price_basis='specific_dates' requires date within trip dates (2026-12-03 to 2026-12-12)."""
    # Accept case: Quote has "Dec 5" which is inside 2026-12-03 to 2026-12-12
    valid_item = CostItem(
        name="Paris Dec 5 Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("600.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="specific_dates",
        trip_type="round_trip",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="Non-stop round trip flight departing Dec 5 is $600 per traveler.",
        ),
    )
    assert verify_evidence(valid_item, price_rules_context) == []

    # Reject case: Quote has "December 25" which is outside 2026-12-03 to 2026-12-12
    out_of_range_item = CostItem(
        name="Paris Dec 25 Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("700.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="specific_dates",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="December 25 winter flight is $700 per adult.",
        ),
    )
    failures = verify_evidence(out_of_range_item, price_rules_context)
    assert any("does not contain a date inside the trip's date range" in f for f in failures)


def test_flight_trip_type_round_trip_accept_and_reject(price_rules_context):
    """trip_type 'round_trip' requires 'round trip', 'round-trip' or 'return'."""
    # Accept: contains "round trip"
    accept_item = CostItem(
        name="Round trip flight",
        category=Category.FLIGHT,
        unit_price=Decimal("600.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="specific_dates",
        trip_type="round_trip",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="Non-stop round trip flight departing Dec 5 is $600 per traveler.",
        ),
    )
    assert verify_evidence(accept_item, price_rules_context) == []

    # Reject: quote does not contain round trip / return
    reject_item = CostItem(
        name="Paris Flight without round trip wording",
        category=Category.FLIGHT,
        unit_price=Decimal("450.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        trip_type="round_trip",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="Flights starting from $450 lowest fare seen.",
        ),
    )
    failures = verify_evidence(reject_item, price_rules_context)
    assert any("has trip_type='round_trip', but quote does not contain 'round trip', 'round-trip', or 'return'" in f for f in failures)


def test_flight_trip_type_one_way_accept_and_reject(price_rules_context):
    """trip_type 'one_way' requires 'one way' or 'one-way'."""
    # Accept: contains "One-way"
    accept_item = CostItem(
        name="One-way flight",
        category=Category.FLIGHT,
        unit_price=Decimal("300.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        trip_type="one_way",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="One-way return fare is $300 per person.",
        ),
    )
    assert verify_evidence(accept_item, price_rules_context) == []

    # Reject: quote lacks 'one way' or 'one-way'
    reject_item = CostItem(
        name="Missing one way wording",
        category=Category.FLIGHT,
        unit_price=Decimal("450.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        trip_type="one_way",
        evidence=Evidence(
            url="https://us.trip.com/paris",
            quote="Flights starting from $450 lowest fare seen.",
        ),
    )
    failures = verify_evidence(reject_item, price_rules_context)
    assert any("has trip_type='one_way', but quote does not contain 'one way' or 'one-way'" in f for f in failures)


def test_per_traveler_accept_and_reject(price_rules_context):
    """per_traveler=True only if quote contains 'per person', 'per traveler', or 'per adult'."""
    # Accept: contains "per person"
    accept_item = CostItem(
        name="Hotel per person",
        category=Category.LODGING,
        unit_price=Decimal("200.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="specific_dates",
        evidence=Evidence(
            url="https://www.booking.com/paris",
            quote="Confirmed booking for Dec 4 to Dec 8: $200 per night per person.",
        ),
    )
    assert verify_evidence(accept_item, price_rules_context) == []

    # Reject: per_traveler=True but quote says "$180 per night total package"
    reject_item = CostItem(
        name="Hotel package",
        category=Category.LODGING,
        unit_price=Decimal("180.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=True,  # VIOLATION: quote does not state per person/traveler/adult
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(
            url="https://www.booking.com/paris",
            quote="Standard room rate is $180 per night total package.",
        ),
    )
    failures = verify_evidence(reject_item, price_rules_context)
    assert any("has per_traveler=True, but quote does not contain 'per person', 'per traveler', or 'per adult'" in f for f in failures)

    # Accept: per_traveler=False when quote does not specify per person
    accept_unspecified = CostItem(
        name="Hotel package unspecified traveler basis",
        category=Category.LODGING,
        unit_price=Decimal("180.00"),
        quantity=Decimal("1"),
        unit_label="night",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(
            url="https://www.booking.com/paris",
            quote="Standard room rate is $180 per night total package.",
        ),
    )
    assert verify_evidence(accept_unspecified, price_rules_context) == []


# ==================== PRICE SEMANTICS & PLAUSIBILITY TESTS ====================

def test_fee_and_discount_context_rejected():
    """'75' in 'Pay only ₹75 convenience fee' and 'Save ₹75 on flights' must be rejected."""
    for quote_text in [
        "Pay only ₹75 convenience fee",
        "Save ₹75 on flights",
    ]:
        ctx = RunContext(
            origin_coords=(19.0760, 72.8777),
            destination_coords=(28.6139, 77.2090),
            usd_rates={"INR": Decimal("0.012")},
        )
        ctx.record_tool_result("search_prices", [{"url": "https://www.makemytrip.com/flights", "content": quote_text}])
        item = CostItem(
            name="Mumbai to Delhi Flight",
            category=Category.FLIGHT,
            unit_price=Decimal("75.00"),
            quantity=Decimal("1"),
            unit_label="flight",
            per_traveler=False,
            currency="INR",
            source="web",
            price_basis="lowest_any_date",
            evidence=Evidence(url="https://www.makemytrip.com/flights", quote=quote_text),
        )
        failures = verify_evidence(item, ctx)
        assert any("the number appears as a fee or discount, not a fare" in f for f in failures)


def test_substring_number_rejected_and_whole_lakh_and_eu_tokens_parsed():
    """75 vs ₹7,500 rejected; '1.299,00' and '1,23,456' parse correctly; 'flights from ₹4,299' accepted."""
    assert not match_price_in_quote("Flight ticket ₹7,500", Decimal("75"))
    assert not match_price_in_quote("Flight ticket ₹1,750", Decimal("75"))
    assert match_price_in_quote("European fare 1.299,00 EUR", Decimal("1299.00"))
    assert match_price_in_quote("Business class ₹1,23,456 total", Decimal("123456"))

    quote = "flights from ₹4,299"
    ctx = RunContext(
        origin_coords=(19.0760, 72.8777),
        destination_coords=(28.6139, 77.2090),
        usd_rates={"INR": Decimal("0.012")},
    )
    ctx.record_tool_result("search_prices", [{"url": "https://www.makemytrip.com/flights", "content": quote}])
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
        evidence=Evidence(url="https://www.makemytrip.com/flights", quote=quote),
    )
    assert verify_evidence(item, ctx) == []


def test_wrong_currency_marker_rejected():
    """Flight/lodging item with wrong or missing currency marker in quote is rejected."""
    quote = "Flight fare is $450 total"
    ctx = RunContext(
        origin_coords=(19.0760, 72.8777),
        destination_coords=(28.6139, 77.2090),
        usd_rates={"INR": Decimal("0.012")},
    )
    ctx.record_tool_result("search_prices", [{"url": "https://www.makemytrip.com/flights", "content": quote}])
    item = CostItem(
        name="Mumbai to Delhi Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("450.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="INR",  # Quote says $450, NOT INR
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(url="https://www.makemytrip.com/flights", quote=quote),
    )
    failures = verify_evidence(item, ctx)
    assert any("price has no currency marker in the quote" in f for f in failures)


def test_flight_implausibly_low_fare_rejected_with_distance_and_amount():
    """Implausibly low flight fare is rejected using computed great-circle distance."""
    # Mumbai (19.0760, 72.8777) -> Delhi (28.6139, 77.2090) ~ 1148 km -> min ~$9.18 USD
    # INR 75 * 0.012 = $0.90 USD < $9.18 USD
    quote = "Special airfare ₹75"
    ctx = RunContext(
        origin_coords=(19.0760, 72.8777),
        destination_coords=(28.6139, 77.2090),
        usd_rates={"INR": Decimal("0.012")},
    )
    ctx.record_tool_result("search_prices", [{"url": "https://www.makemytrip.com/flights", "content": quote}])
    item = CostItem(
        name="Mumbai to Delhi Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("75.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=False,
        currency="INR",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(url="https://www.makemytrip.com/flights", quote=quote),
    )
    failures = verify_evidence(item, ctx)
    assert len(failures) == 1
    assert "1148 km" in failures[0] or "km" in failures[0]
    assert "$0.90" in failures[0]


def test_lodging_floor_rejected():
    """Lodging under LODGING_MIN_USD_PER_NIGHT (default $3 USD) is rejected."""
    quote = "Hostel bed for $2 per night"
    ctx = RunContext()
    ctx.record_tool_result("search_prices", [{"url": "https://www.booking.com/hotel", "content": quote}])
    item = CostItem(
        name="Cheap Hostel",
        category=Category.LODGING,
        unit_price=Decimal("2.00"),
        quantity=Decimal("2"),
        unit_label="night",
        per_traveler=False,
        currency="USD",
        source="web",
        price_basis="lowest_any_date",
        evidence=Evidence(url="https://www.booking.com/hotel", quote=quote),
    )
    failures = verify_evidence(item, ctx)
    assert any("implausibly low" in f for f in failures)
