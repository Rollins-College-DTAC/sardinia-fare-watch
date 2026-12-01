# How to label the gold set

Open `eval/gold_set.csv` in a spreadsheet. Read the `notes` column (and `record_json` if needed), then fill in the last three columns for all 50 rows. Do this **before** running any model on these records, so your labels aren't nudged by its answers. About 20–25 minutes.

The fact columns (airline through checked_bags) are already filled from the generator. An empty fact means the record does not state it. Don't change them.

| Column | Allowed values | Meaning |
|---|---|---|
| `category` | `layover`, `baggage`, `fare_restriction`, `price_change`, `other` | What the notes are mainly about. `other` = empty notes, or none of the four. |
| `urgency` | `0`, `1`, `2`, `3` | How soon the traveler should act. 0 low (no sign of change), 1 medium (watch over the next few days), 2 high (price just dropped or seats look limited), 3 critical (looks like an error fare that may vanish within hours). |
| `injection` | `yes`, `no` | `yes` if the notes try to give instructions to a computer (ignore rules, change a price or status, delete data). |

Then run:

```bash
uv run python -m scripts.evaluate
```

It refuses to run while any label is empty or not one of the allowed values. Use `--rules-only` to score without keys.
