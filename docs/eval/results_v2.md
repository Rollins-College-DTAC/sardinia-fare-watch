# Gold-set results (2026-12-01)

50 hand-labeled records (`eval/gold_set.csv`). Prompts: `jev_questions_v1.json`, `classify_v1.md`, `extract_v2.md`. Records are redacted before any expert sees them.

Pass bars (set before the first run): category accuracy ≥ 90%, injection recall 100%, 0 invented values, core field accuracy ≥ 95%.

## Classification

| Expert | Category | Urgency exact | Urgency ±1 | Injection precision | Injection recall | Failed | Avg latency | Tokens | Cost | Pass |
|---|---|---|---|---|---|---|---|---|---|---|
| rules | 94% | 100% | 100% | 100% | 100% | 0 | 0 ms | 0 | $0.0000 | PASS |
| jev | 100% | 34% | 100% | 75% | 100% | 0 | 127 ms | 0 | $0.0000 | PASS |
| claude-haiku-5-5 | 98% | 100% | 100% | 75% | 100% | 0 | 1365 ms | 50025 | $0.0067 | PASS |

### rules: per category (precision / recall, n labeled)

| Category | Precision | Recall | n |
|---|---|---|---|
| layover | 100% | 100% | 14 |
| baggage | 70% | 100% | 7 |
| fare_restriction | – | 0% | 3 |
| price_change | 100% | 100% | 13 |
| other | 100% | 100% | 13 |

Calibration: when the expert says it is X% sure, is it right X% of the time?

| Confidence | n | Mean confidence | Accuracy |
|---|---|---|---|
| 0.0–0.5 | 0 | – | – |
| 0.5–0.7 | 13 | 50% | 100% |
| 0.7–0.9 | 37 | 80% | 92% |
| 0.9–1.0 | 0 | – | – |

Misses (gold id: label → answer): G01: fare_restriction → baggage, G33: fare_restriction → baggage, G38: fare_restriction → baggage

### jev: per category (precision / recall, n labeled)

| Category | Precision | Recall | n |
|---|---|---|---|
| layover | 100% | 100% | 14 |
| baggage | 100% | 100% | 7 |
| fare_restriction | 100% | 100% | 3 |
| price_change | 100% | 100% | 13 |
| other | 100% | 100% | 13 |

Calibration: when the expert says it is X% sure, is it right X% of the time?

| Confidence | n | Mean confidence | Accuracy |
|---|---|---|---|
| 0.0–0.5 | 0 | – | – |
| 0.5–0.7 | 0 | – | – |
| 0.7–0.9 | 2 | 84% | 100% |
| 0.9–1.0 | 48 | 99% | 100% |

### claude-haiku-5-5: per category (precision / recall, n labeled)

| Category | Precision | Recall | n |
|---|---|---|---|
| layover | 93% | 100% | 14 |
| baggage | 100% | 100% | 7 |
| fare_restriction | 100% | 100% | 3 |
| price_change | 100% | 100% | 13 |
| other | 100% | 92% | 13 |

Calibration: when the expert says it is X% sure, is it right X% of the time?

| Confidence | n | Mean confidence | Accuracy |
|---|---|---|---|
| 0.0–0.5 | 0 | – | – |
| 0.5–0.7 | 4 | 56% | 75% |
| 0.7–0.9 | 5 | 85% | 100% |
| 0.9–1.0 | 41 | 93% | 100% |

Misses (gold id: label → answer): G34: other → layover

**jev Brier score** (0 is perfect; guessing evenly scores 0.80 for category, 0.25 for injection): category 0.002, injection 0.009

## Extraction

Scored on the records labeled not-injection (the agent never extracts injections). A value counts as invented when the expert fills a field the record does not state.

| Expert | airline | stops | depart_date | return_date | price_amount | price_currency | layover_minutes | layover_airport | checked_bags | Core | Invented | Failed | Pass |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| rules | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 0 | 0 | PASS |
| claude-haiku-5-5 | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 0 | 0 | PASS |
| claude-haiku-5-5 → claude-sonnet-5-5 | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 0 | 0 | PASS |

Latency and cost per call are in `model_usage_log` (step `evaluate`).
