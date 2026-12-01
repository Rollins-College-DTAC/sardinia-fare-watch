"""ETL step 7, Load: turn this file's enriched records into typed rows in SQLite.

Quarantined records are never loaded. A duplicate row inside a file (same quote_id)
is loaded once. price_usd is computed here in code, never by a model.
"""

from datetime import date

from tinydb import Query, TinyDB

from agent import rules
from agent.db import Run, now


def price_usd(amount: float | None, currency: str | None, eur_per_usd: float) -> float | None:
    if amount is None or currency is None:
        return None
    return round(amount / eur_per_usd, 2) if currency == "EUR" else amount


def load_file(run: Run, raw: TinyDB, cfg: dict) -> float | None:
    """Load the file's quotes and its imports row. Returns the import's lowest fare in USD."""
    row = run.start("load")
    docs = raw.table("enriched").search(Query().run_id == run.run_id)
    loaded, duplicates, search_days, seen = 0, 0, [], set()
    for doc in docs:
        q = doc["extraction"]
        if doc["status"] == "quarantined" or q is None:
            continue
        if doc["quote_id"] in seen:
            duplicates += 1
            continue
        seen.add(doc["quote_id"])
        search = rules.parse_date(rules.normalize_keys(doc["record"]).get("search_date"))
        depart = date.fromisoformat(q["depart_date"]) if q["depart_date"] else None
        days = (depart - search).days if depart and search else None
        if search:
            search_days.append((search, days))
        c = doc["classification"]
        run.run_sql(
            "load",
            "INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run.run_id, run.file_name, doc["quote_id"], q["airline"], q["stops"],
             q["depart_date"], q["return_date"], search.isoformat() if search else None, days,
             q["price_amount"], q["price_currency"],
             price_usd(q["price_amount"], q["price_currency"], cfg["fx"]["eur_per_usd"]),
             q["layover_minutes"], q["layover_airport"], q["checked_bags"],
             c["category"], c["urgency"], c["expert"], q["expert"], doc["status"], now()),
        )
        loaded += 1
    lowest, n = run.run_sql(
        "load", "SELECT MIN(price_usd), COUNT(*) FROM quotes WHERE run_id = ?", (run.run_id,))[0]
    search, days = max(set(search_days), key=search_days.count) if search_days else (None, None)
    run.run_sql("load", "INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL, ?, NULL)",
                (run.run_id, run.file_name, search.isoformat() if search else None, days, n, lowest, now()))
    run.finish(row, "ok" if lowest is not None else "warning",
               f"{loaded} quotes to SQLite, {duplicates} duplicate rows skipped; "
               f"lowest fare {'$%.2f' % lowest if lowest is not None else 'unknown'}",
               rows_in=len(docs), rows_out=loaded, rows_rejected=len(docs) - loaded)
    return lowest
