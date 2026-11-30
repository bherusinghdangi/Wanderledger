from decimal import Decimal
import pytest
from app.budget.engine import (
    item_amount,
    to_base,
    summarize,
    check_budget,
)
from app.schemas.itinerary import (
    Category,
    CostItem,
    Day,
    Evidence,
    Itinerary,
    Unpriced,
)


def test_multi_currency_conversion():
    # 100 EUR converted to USD base where 1 EUR = 1.08 USD
    rates = {"EUR": Decimal("1.08"), "JPY": Decimal("0.0067")}
    converted_eur = to_base(Decimal("100.00"), "EUR", rates, "USD")
    assert converted_eur == Decimal("108.00")

    # 10000 JPY converted to USD base where 1 JPY = 0.0067 USD
    converted_jpy = to_base(Decimal("10000.00"), "JPY", rates, "USD")
    assert converted_jpy == Decimal("67.00")

    # Base to base conversion
    converted_base = to_base(Decimal("50.00"), "USD", rates, "USD")
    assert converted_base == Decimal("50.00")


def test_missing_rate_raises():
    # Attempting to convert currency not in rates raises ValueError
    rates = {"EUR": Decimal("1.08")}
    with pytest.raises(ValueError, match="Missing exchange rate for currency: GBP"):
        to_base(Decimal("50.00"), "GBP", rates, "USD")


def test_per_traveler_multiplication():
    # Case 1: per_traveler is True -> multiplied by travelers
    item_per_person = CostItem(
        name="Museum Ticket",
        category=Category.ACTIVITY,
        unit_price=Decimal("25.00"),
        quantity=Decimal("1"),
        unit_label="tickets",
        per_traveler=True,
        currency="USD",
        source="llm_estimate",
    )
    amt_3_travelers = item_amount(item_per_person, travelers=3)
    assert amt_3_travelers == Decimal("75.00")

    # Case 2: per_traveler is False -> not multiplied by travelers
    item_fixed = CostItem(
        name="Rental Car",
        category=Category.TRANSPORT,
        unit_price=Decimal("120.00"),
        quantity=Decimal("2"),  # 2 days
        unit_label="days",
        per_traveler=False,
        currency="USD",
        source="llm_estimate",
    )
    amt_fixed = item_amount(item_fixed, travelers=4)
    assert amt_fixed == Decimal("240.00")


def test_over_budget():
    total = Decimal("1550.00")
    budget = Decimal("1500.00")
    result = check_budget(total, budget)

    assert result.within_budget is False
    assert result.over_by == Decimal("50.00")
    assert result.remaining == Decimal("0.00")
    assert result["within_budget"] is False
    # Tuple unpacking support
    within, over, rem = check_budget(total, budget)
    assert within is False
    assert over == Decimal("50.00")
    assert rem == Decimal("0.00")


def test_exactly_on_budget():
    total = Decimal("1000.00")
    budget = Decimal("1000.00")
    result = check_budget(total, budget)

    assert result.within_budget is True
    assert result.over_by == Decimal("0.00")
    assert result.remaining == Decimal("0.00")


def test_under_budget():
    total = Decimal("850.50")
    budget = Decimal("1000.00")
    result = check_budget(total, budget)

    assert result.within_budget is True
    assert result.over_by == Decimal("0.00")
    assert result.remaining == Decimal("149.50")


def test_empty_day():
    itinerary = Itinerary(
        destination="Rome",
        currency="USD",
        days=[
            Day(day=1, items=[]),  # Empty day
            Day(
                day=2,
                items=[
                    CostItem(
                        name="Colosseum Entry",
                        category=Category.ACTIVITY,
                        unit_price=Decimal("20.00"),
                        quantity=Decimal("1"),
                        unit_label="ticket",
                        per_traveler=False,
                        currency="USD",
                        source="llm_estimate",
                    )
                ],
            ),
        ],
        unpriced=[],
    )

    summary = summarize(itinerary, rates={}, travelers=1)
    assert summary.by_day[1] == Decimal("0.00")
    assert summary.by_day[2] == Decimal("20.00")
    assert summary.total == Decimal("20.00")


def test_rounding_edge_case():
    # Unit price with 3-way split or fraction: 33.333... * 3 should quantize exactly to 0.01
    item = CostItem(
        name="Shared Meal",
        category=Category.FOOD,
        unit_price=Decimal("33.33"),
        quantity=Decimal("3"),
        unit_label="portions",
        per_traveler=False,
        currency="USD",
        source="llm_estimate",
    )
    amt = item_amount(item, travelers=1)
    assert amt == Decimal("99.99")

    # Rate multiplication resulting in sub-cent precision: 10.55 * 1.0855 = 11.452025 -> 11.45
    rates = {"EUR": Decimal("1.0855")}
    converted = to_base(Decimal("10.55"), "EUR", rates, "USD")
    assert converted == Decimal("11.45")


def test_unpriced_excluded_from_totals():
    itinerary = Itinerary(
        destination="Kyoto",
        currency="USD",
        days=[
            Day(
                day=1,
                items=[
                    CostItem(
                        name="Hotel",
                        category=Category.LODGING,
                        unit_price=Decimal("100.00"),
                        quantity=Decimal("1"),
                        unit_label="night",
                        per_traveler=False,
                        currency="USD",
                        source="llm_estimate",
                    )
                ],
            )
        ],
        unpriced=[
            Unpriced(
                name="Fushimi Inari Shrine Walk",
                category=Category.ACTIVITY,
                reason="Free public shrine grounds",
            ),
            Unpriced(
                name="Philosopher's Path",
                category=Category.ACTIVITY,
                reason="Public scenic footpath",
            ),
        ],
    )

    summary = summarize(itinerary, rates={}, travelers=1)
    # Totals only include the 100.00 hotel item; unpriced are strictly excluded
    assert summary.total == Decimal("100.00")
    assert summary.priced_count == 1
    assert summary.unpriced_count == 2
    # 1 priced out of 3 total items = 33.33%
    assert summary.coverage_pct == Decimal("33.33")


def test_estimates_kept_separate_from_verified():
    evidence = Evidence(
        url="https://booking.example.com/hotel-roma",
        quote="Confirmed standard double room rate 150 USD/night",
    )
    itinerary = Itinerary(
        destination="Rome",
        currency="USD",
        days=[
            Day(
                day=1,
                items=[
                    CostItem(
                        name="Verified Hotel",
                        category=Category.LODGING,
                        unit_price=Decimal("150.00"),
                        quantity=Decimal("2"),  # 300.00
                        unit_label="nights",
                        per_traveler=False,
                        currency="USD",
                        source="web",
                        evidence=evidence,
                    ),
                    CostItem(
                        name="Estimated Meals",
                        category=Category.FOOD,
                        unit_price=Decimal("40.00"),
                        quantity=Decimal("2"),  # 80.00
                        unit_label="days",
                        per_traveler=False,
                        currency="USD",
                        source="llm_estimate",
                    ),
                ],
            )
        ],
        unpriced=[],
    )

    summary = summarize(itinerary, rates={}, travelers=1)
    assert summary.verified_total == Decimal("300.00")
    assert summary.estimated_total == Decimal("80.00")
    assert summary.total == Decimal("380.00")
    assert summary.by_category["lodging"] == Decimal("300.00")
    assert summary.by_category["food"] == Decimal("80.00")


def test_date_specific_and_indicative_totals():
    """Verifies date_specific_total and indicative_total breakdown and coverage notes."""
    itinerary = Itinerary(
        destination="Tokyo",
        currency="USD",
        days=[
            Day(
                day=1,
                items=[
                    # 1. Date-specific item
                    CostItem(
                        name="Tokyo Hotel Dec 5-8",
                        category=Category.LODGING,
                        unit_price=Decimal("150.00"),
                        quantity=Decimal("3"),  # 450.00
                        unit_label="nights",
                        per_traveler=False,
                        currency="USD",
                        source="web",
                        price_basis="specific_dates",
                        evidence=Evidence(
                            url="https://tokyohotel.com",
                            quote="Confirmed rate Dec 5 to 8: $150 per night",
                        ),
                    ),
                    # 2. Indicative item (lowest_any_date)
                    CostItem(
                        name="Flight lowest fare seen",
                        category=Category.FLIGHT,
                        unit_price=Decimal("500.00"),
                        quantity=Decimal("1"),  # 500.00
                        unit_label="flight",
                        per_traveler=False,
                        currency="USD",
                        source="web",
                        price_basis="lowest_any_date",
                        trip_type="round_trip",
                        evidence=Evidence(
                            url="https://flights.com",
                            quote="Fares starting from $500 round trip",
                        ),
                    ),
                    # 3. Indicative item (typical / estimate)
                    CostItem(
                        name="Estimated Daily Dining",
                        category=Category.FOOD,
                        unit_price=Decimal("50.00"),
                        quantity=Decimal("3"),  # 150.00
                        unit_label="days",
                        per_traveler=False,
                        currency="USD",
                        source="llm_estimate",
                        price_basis="typical",
                    ),
                ],
            )
        ],
        unpriced=[
            Unpriced(name="Subway Metro Pass", category=Category.TRANSPORT, reason="Variable fares"),
        ],
    )

    summary = summarize(itinerary, rates={}, travelers=1)

    # Date specific: Hotel 450.00
    assert summary.date_specific_total == Decimal("450.00")
    assert summary.date_specific_count == 1

    # Indicative: Flight (500.00) + Food (150.00) = 650.00
    assert summary.indicative_total == Decimal("650.00")
    assert summary.indicative_count == 2

    # Both included in total
    assert summary.total == Decimal("1100.00")
    assert summary.total == summary.date_specific_total + summary.indicative_total

    # Coverage notes check
    assert len(summary.coverage_notes) >= 2
    assert any("Includes 2 indicative prices that are not quotes for your dates." in note for note in summary.coverage_notes)
    assert any("1 expenditure could not be priced from sources." in note for note in summary.coverage_notes)
    assert any("1 price confirmed for your specific travel dates." in note for note in summary.coverage_notes)
