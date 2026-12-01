"""What each expert must return. Pydantic validates every answer before it is used."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Airline = Literal["ITA Airways", "Lufthansa", "British Airways", "Delta", "Air France"]
Category = Literal["layover", "baggage", "fare_restriction", "price_change", "other"]
URGENCY = ["low", "medium", "high", "critical"]


class Classification(BaseModel):
    category: Category
    category_confidence: float = Field(ge=0, le=1)
    urgency: int = Field(ge=0, le=3, description="0 low, 1 medium, 2 high, 3 critical")
    injection: bool


class Explanation(BaseModel):
    explanation: str = Field(description="one or two plain sentences for the person reviewing the hold")


class FareQuote(BaseModel):
    """Values pulled out of one messy quote. null when the record doesn't state it."""
    quote_id: str | None
    airline: Airline | None
    stops: int | None = Field(ge=0, le=3)
    depart_date: date | None
    return_date: date | None
    price_amount: float | None = Field(gt=0)
    price_currency: Literal["USD", "EUR"] | None
    layover_minutes: int | None = Field(ge=0)
    layover_airport: str | None = Field(description="3-letter IATA code")
    checked_bags: int | None = Field(ge=0)
    summary: str | None = Field(description="one short sentence about the notes")
    confidence: Literal["high", "low"]
