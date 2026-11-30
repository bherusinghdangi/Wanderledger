from datetime import date
from decimal import Decimal, InvalidOperation
from typing import List, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class TripRequest(BaseModel):
    """Trip planning request schema with strict Pydantic v2 validation."""

    origin: str = Field(..., min_length=1, description="Origin city")
    destination: str = Field(..., min_length=1, description="Destination city")
    start_date: date = Field(..., description="Trip start date (YYYY-MM-DD)")
    end_date: date = Field(..., description="Trip end date (YYYY-MM-DD)")
    budget: Decimal = Field(..., description="Budget in user currency")
    currency: str = Field(..., min_length=3, max_length=3, description="3-letter currency code")
    travelers: int = Field(..., ge=1, le=20, description="Number of travelers (1 to 20)")
    interests: List[str] = Field(default_factory=list, description="Traveler interests")
    style: Literal["budget", "mid", "luxury"] = Field(..., description="Travel style")
    trip_type: Literal["round_trip", "one_way"] = Field(default="round_trip", description="Flight trip type")

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if not isinstance(v, str):
            raise ValueError("Currency must be a string")
        v = v.strip().upper()
        if len(v) != 3 or not v.isalpha():
            raise ValueError("Currency must be a 3-letter alphabetic code")
        return v

    @field_validator("budget", mode="before")
    @classmethod
    def validate_budget(cls, v) -> Decimal:
        if v is None:
            raise ValueError("Budget is required")
        try:
            d = Decimal(str(v)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid budget amount: {v}") from exc
        if d <= Decimal("0.00"):
            raise ValueError("budget must be greater than 0")
        return d

    @model_validator(mode="after")
    def validate_dates(self) -> "TripRequest":
        today = date.today()
        if self.start_date < today:
            raise ValueError("start_date cannot be in the past")
        if self.end_date < self.start_date:
            raise ValueError("end_date must be greater than or equal to start_date")
        length = (self.end_date - self.start_date).days + 1
        if length > 14:
            raise ValueError(f"trip length ({length} days) must be 14 days or less")
        return self
