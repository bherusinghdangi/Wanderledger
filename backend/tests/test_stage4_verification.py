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
            "url": "https://hotels.example.com/paris-center",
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
            url="https://hotels.example.com/paris-center",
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
            url="https://hotels.example.com/paris-center",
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
