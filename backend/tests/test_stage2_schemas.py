from datetime import date, timedelta
from decimal import Decimal
import pytest
from pydantic import ValidationError
from app.schemas.itinerary import (
    Category,
    CostItem,
    Evidence,
    Activity,
    Day,
    Unpriced,
    Itinerary,
)
from app.schemas.trip_request import TripRequest


def test_evidence_required_for_web_items():
    # source="web" without evidence MUST raise ValidationError
    with pytest.raises(ValidationError, match="evidence is required when source='web'"):
        CostItem(
            name="Museum Pass",
            category=Category.ACTIVITY,
            unit_price=Decimal("30.00"),
            quantity=Decimal("1"),
            unit_label="pass",
            per_traveler=True,
            currency="USD",
            source="web",
            evidence=None,
        )

    # source="web" with valid evidence passes
    ev = Evidence(url="https://tickets.example.com", quote="Admission 30 USD")
    valid_item = CostItem(
        name="Museum Pass",
        category=Category.ACTIVITY,
        unit_price=Decimal("30.00"),
        quantity=Decimal("1"),
        unit_label="pass",
        per_traveler=True,
        currency="USD",
        source="web",
        evidence=ev,
    )
    assert valid_item.evidence.url == "https://tickets.example.com"


def test_evidence_forbidden_for_llm_estimate_items():
    # source="llm_estimate" with evidence MUST raise ValidationError
    ev = Evidence(url="https://tickets.example.com", quote="Quote")
    with pytest.raises(ValidationError, match="evidence is forbidden when source='llm_estimate'"):
        CostItem(
            name="Estimated Taxi",
            category=Category.TRANSPORT,
            unit_price=Decimal("25.00"),
            quantity=Decimal("1"),
            unit_label="ride",
            per_traveler=False,
            currency="USD",
            source="llm_estimate",
            evidence=ev,
        )

    # source="llm_estimate" without evidence passes
    valid_estimate = CostItem(
        name="Estimated Taxi",
        category=Category.TRANSPORT,
        unit_price=Decimal("25.00"),
        quantity=Decimal("1"),
        unit_label="ride",
        per_traveler=False,
        currency="USD",
        source="llm_estimate",
        evidence=None,
    )
    assert valid_estimate.evidence is None


def test_request_validation_failures():
    today = date.today()

    # 1. Budget <= 0
    with pytest.raises(ValidationError, match="budget must be greater than 0"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=5),
            end_date=today + timedelta(days=10),
            budget=Decimal("0.00"),
            currency="USD",
            travelers=1,
            style="mid",
        )

    with pytest.raises(ValidationError, match="budget must be greater than 0"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=5),
            end_date=today + timedelta(days=10),
            budget=Decimal("-500.00"),
            currency="USD",
            travelers=1,
            style="mid",
        )

    # 2. start_date in the past
    past_date = today - timedelta(days=1)
    with pytest.raises(ValidationError, match="start_date cannot be in the past"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=past_date,
            end_date=past_date + timedelta(days=5),
            budget=Decimal("1500.00"),
            currency="USD",
            travelers=1,
            style="mid",
        )

    # 3. end_date < start_date
    with pytest.raises(ValidationError, match="end_date must be greater than or equal to start_date"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=10),
            end_date=today + timedelta(days=5),
            budget=Decimal("1500.00"),
            currency="USD",
            travelers=1,
            style="mid",
        )

    # 4. trip length > 14 days (15 days inclusive)
    start = today + timedelta(days=10)
    end_15 = start + timedelta(days=14)  # 15 days total
    with pytest.raises(ValidationError, match="must be 14 days or less"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=start,
            end_date=end_15,
            budget=Decimal("2000.00"),
            currency="USD",
            travelers=1,
            style="mid",
        )

    # 5. travelers out of bounds (1 to 20)
    with pytest.raises(ValidationError):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=6),
            budget=Decimal("2000.00"),
            currency="USD",
            travelers=0,
            style="mid",
        )

    with pytest.raises(ValidationError):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=6),
            budget=Decimal("2000.00"),
            currency="USD",
            travelers=21,
            style="mid",
        )

    # 6. invalid currency (must be 3 letters)
    with pytest.raises(ValidationError, match="Currency must be a 3-letter alphabetic code"):
        TripRequest(
            origin="New York",
            destination="London",
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=6),
            budget=Decimal("2000.00"),
            currency="US",
            travelers=2,
            style="mid",
        )


def test_valid_trip_request():
    today = date.today()
    req = TripRequest(
        origin="San Francisco",
        destination="Tokyo",
        start_date=today + timedelta(days=30),
        end_date=today + timedelta(days=43),  # exactly 14 days
        budget=Decimal("4500.00"),
        currency="usd",
        travelers=2,
        interests=["food", "temples"],
        style="luxury",
    )
    assert req.currency == "USD"
    assert req.budget == Decimal("4500.00")
    assert req.travelers == 2
    assert req.style == "luxury"
    assert len(req.interests) == 2


def test_activity_and_day_schema():
    act = Activity(
        slot="morning",
        name="Eiffel Tower Visit",
        xid="W123456",
        lat=48.8584,
        lon=2.2945,
    )
    day = Day(day=1, activities=[act], items=[])
    assert day.day == 1
    assert len(day.activities) == 1
    assert day.activities[0].slot == "morning"


def test_cost_item_price_basis_and_trip_type():
    # Defaults to unknown for price_basis and None for trip_type
    item = CostItem(
        name="Tour Ticket",
        category=Category.ACTIVITY,
        unit_price=Decimal("40.00"),
        quantity=Decimal("1"),
        unit_label="ticket",
        per_traveler=True,
        currency="USD",
        source="llm_estimate",
    )
    assert item.price_basis == "unknown"
    assert item.trip_type is None

    # Normalizes price_basis and trip_type
    flight_item = CostItem(
        name="Flight",
        category=Category.FLIGHT,
        unit_price=Decimal("500.00"),
        quantity=Decimal("1"),
        unit_label="flight",
        per_traveler=True,
        currency="USD",
        source="web",
        price_basis="lowest-any-date",  # normalizes to lowest_any_date
        trip_type="round-trip",          # normalizes to round_trip
        evidence=Evidence(url="https://flight.com", quote="round trip 500 USD per person"),
    )
    assert flight_item.price_basis == "lowest_any_date"
    assert flight_item.trip_type == "round_trip"
