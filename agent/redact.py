"""Mask anything that looks like personal data before a record reaches any model."""

import re

PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
    (re.compile(r"(?:\+1[\s.-]?)?(?:\(\d{3}\)\s?|\b\d{3}[\s.-])\d{3}[\s.-]\d{4}\b"), "[PHONE]"),
    (re.compile(r"(?i)(traveler|passenger|booked for)(:?\s+)[A-Z][a-z]+ [A-Z][a-z]+"), r"\1\2[NAME]"),
]


def redact_text(text: str) -> tuple[str, int]:
    count = 0
    for pattern, replacement in PATTERNS:
        text, n = pattern.subn(replacement, text)
        count += n
    return text, count


def redact_record(record: dict) -> tuple[dict, int]:
    """Return a redacted copy of the record and how many values were masked."""
    out, total = {}, 0
    for key, value in record.items():
        if isinstance(value, str):
            value, n = redact_text(value)
            total += n
        out[key] = value
    return out, total
