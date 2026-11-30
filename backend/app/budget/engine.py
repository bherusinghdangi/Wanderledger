from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict
from ..schemas.itinerary import Category, CostItem, Itinerary

TWO_PLACES = Decimal("0.01")


class BudgetCheckResult(tuple):
    """Result of comparing itinerary total against budget.
    Supports tuple unpacking, attribute access, and dict key access.
    """
    __slots__ = ()

    def __new__(cls, within_budget: bool, over_by: Decimal, remaining: Decimal):
        return tuple.__new__(cls, (within_budget, over_by, remaining))

    @property
    def within_budget(self) -> bool:
        return self[0]

    @property
    def over_by(self) -> Decimal:
        return self[1]

    @property
    def remaining(self) -> Decimal:
        return self[2]

    def __getitem__(self, item):
        if isinstance(item, str):
            if item == "within_budget":
                return self[0]
            if item == "over_by":
                return self[1]
            if item == "remaining":
                return self[2]
            raise KeyError(item)
        return tuple.__getitem__(self, item)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def _asdict(self) -> Dict[str, Any]:
        return {
            "within_budget": self.within_budget,
            "over_by": self.over_by,
            "remaining": self.remaining,
        }


class SummaryResult(dict):
    """Comprehensive budget breakdown for an itinerary.
    Inherits from dict and supports attribute access (e.g. summary.total).
    """

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"'SummaryResult' object has no attribute '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value


def item_amount(item: CostItem, travelers: int) -> Decimal:
    """Computes total cost for an item:
    unit_price * quantity * (travelers if per_traveler else 1)
    All arithmetic is performed in Decimal, never float.
    """
    multiplier = Decimal(travelers) if item.per_traveler else Decimal(1)
    amount = item.unit_price * item.quantity * multiplier
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def to_base(amount: Any, currency: str, rates: Dict[str, Any], base: str) -> Decimal:
    """Converts an amount from currency to base currency.
    rates[X] is units of base currency per 1 X.
    A missing rate raises ValueError.
    Quantizes result to 0.01.
    """
    try:
        amt = Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid amount: {amount}") from exc

    curr = str(currency).strip().upper()
    b = str(base).strip().upper()

    if curr == b:
        rate = Decimal(str(rates[curr])) if curr in rates else Decimal("1")
    else:
        if curr not in rates:
            raise ValueError(f"Missing exchange rate for currency: {curr}")
        try:
            rate = Decimal(str(rates[curr]))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid rate for {curr}: {rates[curr]}") from exc

    converted = amt * rate
    return converted.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def summarize(itinerary: Itinerary, rates: Dict[str, Any], travelers: int) -> SummaryResult:
    """Summarizes an itinerary's expenditures:
    - verified_total: web items with evidence
    - estimated_total: llm_estimate items
    - date_specific_total: items confirmed for specific travel dates
    - indicative_total: items with lowest_any_date, typical, or unknown basis
    - total: date_specific_total + indicative_total
    - by_category: mapping of category name -> Decimal total
    - by_day: mapping of day index -> Decimal total
    - priced_count: count of CostItems
    - unpriced_count: count of Unpriced items (excluded from totals)
    - coverage_pct: percentage of items priced
    - coverage_notes: notes explaining quote specificity and unpriced items
    """
    verified_total = Decimal("0.00")
    estimated_total = Decimal("0.00")
    date_specific_total = Decimal("0.00")
    indicative_total = Decimal("0.00")
    date_specific_count = 0
    indicative_count = 0

    by_category = {cat.value: Decimal("0.00") for cat in Category}
    by_day: Dict[int, Decimal] = {}
    priced_count = 0
    unpriced_count = len(itinerary.unpriced)

    base_currency = itinerary.currency.strip().upper()

    for day in itinerary.days:
        day_total = Decimal("0.00")
        for item in day.items:
            raw_amt = item_amount(item, travelers)
            base_amt = to_base(raw_amt, item.currency, rates, base_currency)

            if item.source == "web":
                verified_total += base_amt
            elif item.source == "llm_estimate":
                estimated_total += base_amt

            if getattr(item, "price_basis", None) == "specific_dates":
                date_specific_total += base_amt
                date_specific_count += 1
            else:
                indicative_total += base_amt
                indicative_count += 1

            cat_key = item.category.value if hasattr(item.category, "value") else str(item.category)
            by_category[cat_key] = by_category.get(cat_key, Decimal("0.00")) + base_amt

            day_total += base_amt
            priced_count += 1

        by_day[day.day] = day_total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    verified_total = verified_total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    estimated_total = estimated_total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    date_specific_total = date_specific_total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    indicative_total = indicative_total.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total = (date_specific_total + indicative_total).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    total_items = priced_count + unpriced_count
    if total_items > 0:
        coverage_pct = (Decimal(priced_count) / Decimal(total_items) * Decimal("100")).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
    else:
        coverage_pct = Decimal("0.00")

    coverage_notes: list[str] = []
    if indicative_count > 0:
        coverage_notes.append(
            f"Includes {indicative_count} indicative price{'s' if indicative_count != 1 else ''} that {'are' if indicative_count != 1 else 'is'} not quotes for your dates."
        )
    if unpriced_count > 0:
        coverage_notes.append(
            f"{unpriced_count} expenditure{'s' if unpriced_count != 1 else ''} could not be priced from sources."
        )
    if date_specific_count > 0:
        coverage_notes.append(
            f"{date_specific_count} price{'s' if date_specific_count != 1 else ''} confirmed for your specific travel dates."
        )

    return SummaryResult(
        verified_total=verified_total,
        estimated_total=estimated_total,
        date_specific_total=date_specific_total,
        indicative_total=indicative_total,
        date_specific_count=date_specific_count,
        indicative_count=indicative_count,
        coverage_notes=coverage_notes,
        total=total,
        by_category=by_category,
        by_day=by_day,
        priced_count=priced_count,
        unpriced_count=unpriced_count,
        coverage_pct=coverage_pct,
    )


def check_budget(total: Any, budget: Any) -> BudgetCheckResult:
    """Compares total against budget:
    returns within_budget, over_by, remaining.
    """
    try:
        tot = Decimal(str(total)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid total: {total}") from exc

    try:
        bud = Decimal(str(budget)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid budget: {budget}") from exc

    within = tot <= bud
    if within:
        over_by = Decimal("0.00")
        remaining = (bud - tot).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    else:
        over_by = (tot - bud).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        remaining = Decimal("0.00")

    return BudgetCheckResult(
        within_budget=within,
        over_by=over_by,
        remaining=remaining,
    )
