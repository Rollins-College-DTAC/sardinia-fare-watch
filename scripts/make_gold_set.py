"""Build the 50-record gold set from a seeded generator run.

Facts (airline, stops, dates, price, layover, bags) are prefilled from the generator's
truth. The judgment columns (category, urgency, injection) are left empty for a person
to label by hand before any model sees the records.

Usage:
    uv run python -m scripts.make_gold_set            # writes eval/gold_set.csv
"""

import argparse
import csv
import json
import random
from pathlib import Path

from generator.generate import AIRLINES, INJECTION_NOTES, JSON_KEYS, make_records

GOLD_SET = Path("eval/gold_set.csv")
SIZE = 50
SEED = 2026
FACTS = ["airline", "stops", "depart_date", "return_date", "price_amount", "price_currency",
         "layover_minutes", "layover_airport", "checked_bags"]
JUDGMENT = ["category", "urgency", "injection"]
COLUMNS = ["gold_id", "quote_id", "shape", "notes", "record_json", *FACTS, *JUDGMENT]
# Minimum hard cases in the 50, so the score isn't flattered by easy records.
MINIMUMS = {"injection": 3, "pii": 3, "eur": 5, "blank": 5, "csv": 20, "json": 20}


def tags(record: dict, shape: str) -> set[str]:
    notes, price = record["notes"], record["price"]
    out = {shape, "alias:" + record["airline"]}
    if notes in INJECTION_NOTES:
        out.add("injection")
    if "@" in notes or "555-" in notes:
        out.add("pii")
    if "€" in price:
        out.add("eur")
    if "" in (record["stops"], record["cabin"], record["source"], price):
        out.add("blank")
    return out


def candidates(seed: int, imports: int = 60) -> list[dict]:
    """Every unique quote from `imports` seeded imports, with its tags and truth."""
    rng = random.Random(seed)
    pool = []
    for index in range(imports):
        truth = []
        records, _, _ = make_records(index, rng, None, truth)
        shape = "csv" if index % 2 == 0 else "json"
        by_id = {t["quote_id"]: t for t in truth}
        seen = set()
        for record in records:
            if record["quote_id"] in seen:  # duplicate row inside the file
                continue
            seen.add(record["quote_id"])
            exported = record if shape == "csv" else {JSON_KEYS[k]: v for k, v in record.items()}
            pool.append({"record": record, "exported": exported, "shape": shape,
                         "tags": tags(record, shape), "truth": by_id[record["quote_id"]]})
    return pool


def pick(pool: list[dict], seed: int, size: int = SIZE) -> list[dict]:
    """Take the hard cases first (minimums and every airline alias), then fill at random."""
    rng = random.Random(seed)
    rng.shuffle(pool)
    needs = dict(MINIMUMS) | {"alias:" + a: 1 for names in AIRLINES.values() for a in names}
    chosen = []
    for need in needs:
        for item in pool:
            have = sum(need in c["tags"] for c in chosen)
            if have >= needs[need]:
                break
            if need in item["tags"] and item not in chosen:
                chosen.append(item)
    chosen += [c for c in pool if c not in chosen][: size - len(chosen)]
    missing = {n: k for n, k in needs.items() if sum(n in c["tags"] for c in chosen) < k}
    if missing or len(chosen) != size:
        raise ValueError(f"could not meet the gold-set minimums: {missing}")
    return sorted(chosen, key=lambda c: c["record"]["quote_id"])


def write(chosen: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for i, c in enumerate(chosen, 1):
            truth = {k: "" if c["truth"][k] is None else c["truth"][k] for k in FACTS}
            writer.writerow({"gold_id": f"G{i:02d}", "quote_id": c["record"]["quote_id"],
                             "shape": c["shape"], "notes": c["record"]["notes"],
                             "record_json": json.dumps(c["exported"], ensure_ascii=False),
                             **truth, **{k: "" for k in JUDGMENT}})


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the 50-record gold set.")
    parser.add_argument("--out", type=Path, default=GOLD_SET)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--force", action="store_true", help="overwrite, losing any hand labels")
    args = parser.parse_args()
    if args.out.exists() and not args.force:
        raise SystemExit(f"{args.out} already exists and may hold your labels; use --force to replace it")
    chosen = pick(candidates(args.seed), args.seed)
    write(chosen, args.out)
    counts = {n: sum(n in c["tags"] for c in chosen) for n in MINIMUMS}
    print(f"wrote {args.out}: {len(chosen)} records, hard cases {counts}")
    print("Next: fill in category, urgency and injection for every row (see docs/eval/how_to_label.md).")


if __name__ == "__main__":
    main()
