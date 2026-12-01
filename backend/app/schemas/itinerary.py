from datetime import date as dt_date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


class Category(str, Enum):
    """Cost item and unpriced expenditure category."""
    FLIGHT = "flight"
    LODGING = "lodging"
    FOOD = "food"
    ACTIVITY = "activity"
    TRANSPORT = "transport"
    OTHER = "other"


class Evidence(BaseModel):
    """Citation evidence verifying a web-sourced price."""
    url: str = Field(..., min_length=1, description="Source URL")
    quote: str = Field(..., min_length=1, description="Quoted snippet or rate details")


class CostItem(BaseModel):
    """Priced expenditure item with verifiable source or LLM estimate.
    Enforces that 'web' items require evidence and 'llm_estimate' items forbid evidence.
    """
    name: str = Field(..., min_length=1, description="Item name or description")
    category: Category = Field(..., description="Expenditure category")
    unit_price: Decimal = Field(..., description="Unit price (Decimal >= 0)")
    quantity: Decimal = Field(..., description="Quantity/count (Decimal > 0)")
    unit_label: str = Field(..., min_length=1, description="Unit label e.g. 'per night', 'tickets'")
    per_traveler: bool = Field(..., description="Whether cost multiplies by number of travelers")
    currency: str = Field(..., min_length=3, max_length=3, description="3-letter currency code")
    source: Literal["web", "llm_estimate"] = Field(..., description="Source of price")
    evidence: Optional[Evidence] = Field(default=None, description="Citation evidence")
    price_basis: Literal["specific_dates", "lowest_any_date", "typical", "unknown"] = Field(
        default="unknown",
        description="Basis of the price quote: specific_dates, lowest_any_date, typical, or unknown",
    )
    trip_type: Optional[Literal["round_trip", "one_way", "unknown"]] = Field(
        default=None,
        description="Trip type for flights ('round_trip', 'one_way', 'unknown'), flights only",
    )
    source_host: Optional[str] = Field(
        default=None,
        description="Normalized hostname of the cited price source",
    )
    source_trusted: bool = Field(
        default=False,
        description="Whether the source host is on the trusted allowlist for its category",
    )

    @field_validator("price_basis", mode="before")
    @classmethod
    def validate_price_basis(cls, v: Any) -> str:
        if not v:
            return "unknown"
        s = str(v).strip().lower().replace("-", "_")
        if s in ("specific_dates", "lowest_any_date", "typical", "unknown"):
            return s
        return "unknown"

    @field_validator("trip_type", mode="before")
    @classmethod
    def validate_trip_type(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip().lower().replace("-", "_")
        if s in ("round_trip", "one_way", "unknown"):
            return s
        return "unknown"

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if not isinstance(v, str):
            raise ValueError("Currency must be a string")
        v = v.strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise ValueError("Currency must be a 3-letter alphabetic code")
        return v

    @field_validator("unit_price", mode="before")
    @classmethod
    def validate_unit_price(cls, v: Any) -> Decimal:
        if v is None:
            raise ValueError("unit_price is required")
        try:
            d = Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid unit_price: {v}") from exc
        if d < Decimal("0.00"):
            raise ValueError("unit_price must be greater than or equal to 0")
        return d

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_quantity(cls, v: Any) -> Decimal:
        if v is None:
            raise ValueError("quantity is required")
        try:
            d = Decimal(str(v))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid quantity: {v}") from exc
        if d <= Decimal("0"):
            raise ValueError("quantity must be strictly greater than 0")
        return d

    @model_validator(mode="after")
    def validate_evidence_by_source(self) -> "CostItem":
        if self.source == "web":
            if self.evidence is None:
                raise ValueError("evidence is required when source='web'")
        elif self.source == "llm_estimate":
            if self.evidence is not None:
                raise ValueError("evidence is forbidden when source='llm_estimate'")
        return self


class Activity(BaseModel):
    """Scheduled activity during a day slot."""
    slot: Literal["morning", "afternoon", "evening"] = Field(..., description="Time of day slot")
    name: str = Field(..., min_length=1, description="Activity title")
    xid: Optional[str] = Field(default=None, description="OpenTripMap ID")
    lat: Optional[float] = Field(default=None, description="Latitude")
    lon: Optional[float] = Field(default=None, description="Longitude")


class Day(BaseModel):
    """Itinerary for a single day."""
    day: int = Field(..., ge=1, description="Day index starting at 1")
    date: Optional[dt_date] = Field(default=None, description="Calendar date")
    activities: List[Activity] = Field(default_factory=list, description="Activities for the day")
    items: List[CostItem] = Field(default_factory=list, description="Itemized costs for the day")
    weather: Optional[Any] = Field(default=None, description="Weather forecast summary (set by code)")


class Unpriced(BaseModel):
    """Activity or expenditure without a known cost."""
    name: str = Field(..., min_length=1, description="Item or activity name")
    category: Category = Field(..., description="Category")
    reason: str = Field(..., min_length=1, description="Explanation why price is not available")


class Itinerary(BaseModel):
    """Full travel itinerary with days and unpriced items."""
    destination: str = Field(..., min_length=1, description="Target destination")
    currency: str = Field(..., min_length=3, max_length=3, description="User's base currency")
    days: List[Day] = Field(default_factory=list, description="Planned days")
    unpriced: List[Unpriced] = Field(default_factory=list, description="Unpriced items")
    served_by: Optional[Dict[str, Any]] = Field(default=None, description="Metadata of provider/model that served this plan")

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if isinstance(v, str):
            return v.strip().upper()
        return "USD"
