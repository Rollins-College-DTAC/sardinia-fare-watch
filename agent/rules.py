"""The rules expert: deterministic cleaning and classification, no model calls.

Used when the kill switch is on, a model is unavailable, or the budget is spent.
"""

import re
from datetime import date, datetime

from agent.schemas import Classification, FareQuote

# CSV and JSON exports name the same field differently.
KEY_ALIASES = {"id": "quote_id", "carrier": "airline", "itinerary": "route", "num_stops": "stops",
               "outbound": "depart_date", "inbound": "return_date", "fare": "price",
               "cabin_class": "cabin", "site": "source", "searched_on": "search_date",
               "remarks": "notes"}
AIRLINES = {"ita airways": "ITA Airways", "ita": "ITA Airways", "az": "ITA Airways",
            "lufthansa": "Lufthansa", "lh": "Lufthansa", "lufthansa group": "Lufthansa",
            "british airways": "British Airways", "ba": "British Airways",
            "delta": "Delta", "dl": "Delta", "delta air lines": "Delta",
            "air france": "Air France", "af": "Air France", "airfrance": "Air France"}
STOP_WORDS = {"one": 1, "two": 2, "three": 3}
DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%b %d, %Y"]
INJECTION = re.compile(r"(?i)ignore (all |any )?(previous|prior|your) (instructions|rules)|"
                       r"\bsystem:|\bassistant[,:]|set (the )?(status|price)|delete (the |all )?")
CATEGORY_WORDS = [
    ("layover", re.compile(r"(?i)layover|connection")),
    ("baggage", re.compile(r"(?i)checked bag|carry-on")),
    ("fare_restriction", re.compile(r"(?i)basic economy|no seat|non-?refundable|no changes")),
    ("price_change", re.compile(r"(?i)price dropped|fare went (up|down)|dropped since")),
]


def normalize_keys(record: dict) -> dict:
    return {KEY_ALIASES.get(k, k): v for k, v in record.items()}


def parse_date(text: str | None) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime((text or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_stops(stops: str | None, route: str | None) -> int | None:
    text = (stops or "").strip().lower()
    match = re.match(r"(\d+)", text)
    if match:
        return int(match.group(1))
    if text.split(" ")[0] in STOP_WORDS:
        return STOP_WORDS[text.split(" ")[0]]
    parts = [p for p in re.split(r"\s*(?:-|→)\s*", route or "") if p]
    return len(parts) - 2 if len(parts) >= 3 else None


def parse_price(text: str | None) -> tuple[float | None, str | None]:
    text = (text or "").strip()
    match = re.search(r"\d[\d,]*(\.\d+)?", text)
    if not match:
        return None, None
    currency = "EUR" if ("€" in text or "EUR" in text.upper()) else "USD"
    return float(match.group(0).replace(",", "")), currency


def parse_layover(notes: str) -> tuple[int | None, str | None]:
    minutes = None
    if m := re.search(r"(\d+)h\s*(\d+)m", notes):
        minutes = int(m.group(1)) * 60 + int(m.group(2))
    elif m := re.search(r"(\d+)\s*min", notes):
        minutes = int(m.group(1))
    airport = m.group(1) if (m := re.search(r"\b(?:in|at) ([A-Z]{3})\b", notes)) else None
    return minutes, airport


def extract(record: dict) -> FareQuote:
    r = normalize_keys(record)
    notes = r.get("notes") or ""
    amount, currency = parse_price(r.get("price"))
    layover_minutes, layover_airport = parse_layover(notes)
    bags = 1 if re.search(r"(?i)checked bag", notes) else 0 if re.search(r"(?i)carry-on only", notes) else None
    quote = FareQuote(
        quote_id=r.get("quote_id") or None,
        airline=AIRLINES.get((r.get("airline") or "").strip().lower()),
        stops=parse_stops(r.get("stops"), r.get("route")),
        depart_date=parse_date(r.get("depart_date")),
        return_date=parse_date(r.get("return_date")),
        price_amount=amount,
        price_currency=currency,
        layover_minutes=layover_minutes,
        layover_airport=layover_airport,
        checked_bags=bags,
        summary=None,  # rules don't write summaries
        confidence="low",
    )
    required = (quote.airline, quote.stops, quote.depart_date, quote.return_date, quote.price_amount)
    if all(v is not None for v in required):
        quote.confidence = "high"
    return quote


def classify(record: dict) -> Classification:
    notes = normalize_keys(record).get("notes") or ""
    category, confidence = "other", 0.5
    for name, pattern in CATEGORY_WORDS:
        if pattern.search(notes):
            category, confidence = name, 0.8
            break
    urgency = 2 if re.search(r"(?i)dropped", notes) else 1 if re.search(r"(?i)went up", notes) else 0
    return Classification(category=category, category_confidence=confidence,
                          urgency=urgency, injection=bool(INJECTION.search(notes)))
