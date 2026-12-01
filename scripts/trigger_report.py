"""How well does the z-score trigger find the anomalies the generator seeded?

Compares generator_log.csv (truth) with decision_log (what the agent decided) and
writes docs/trigger_report.md with precision and recall, overall and by anomaly kind.

Usage:
    uv run python -m scripts.trigger_report
"""

import argparse
import csv
from pathlib import Path

from agent.db import connect
from generator.generate import GENERATOR_LOG


def score(truth: dict[str, str], fired: dict[str, bool]) -> dict:
    """truth: file -> anomaly kind ('' if none); fired: file -> did the trigger fire."""
    files = [f for f in fired if f in truth]
    tp = sum(1 for f in files if fired[f] and truth[f])
    fp = sum(1 for f in files if fired[f] and not truth[f])
    fn = sum(1 for f in files if not fired[f] and truth[f])
    by_kind = {}
    for kind in sorted({truth[f] for f in files if truth[f]}):
        seeded = [f for f in files if truth[f] == kind]
        by_kind[kind] = (sum(fired[f] for f in seeded), len(seeded))
    return {"n": len(files), "tp": tp, "fp": fp, "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None, "by_kind": by_kind}


def pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Trigger precision and recall vs the generator log.")
    parser.add_argument("--log", type=Path, default=GENERATOR_LOG)
    parser.add_argument("--out", type=Path, default=Path("docs/trigger_report.md"))
    args = parser.parse_args()
    with args.log.open(newline="") as f:
        truth = {r["file_name"]: r["anomaly_kind"] for r in csv.DictReader(f) if r["kind"] == "import"}
    conn = connect()
    rows = conn.execute("SELECT i.file_name, d.fired, d.statistic FROM decision_log d"
                        " JOIN imports i ON i.run_id = d.run_id WHERE d.rule = 'anomaly'").fetchall()
    conn.close()
    fired = {f: bool(x) for f, x, _ in rows}
    untested = sum(1 for _, _, z in rows if z is None)
    s = score(truth, fired)
    lines = ["# Trigger report", "",
             "Rule: hold an import when its lowest fare is more than 3 standard deviations from the "
             "last 60 published imports (|z| > 3).", "",
             "```math", r"\mathrm{precision} = \frac{TP}{TP + FP}, \qquad \mathrm{recall} = \frac{TP}{TP + FN}",
             "```", "",
             f"Imports decided: {s['n']} ({untested} published untested while history was short). "
             f"TP {s['tp']}, FP {s['fp']}, FN {s['fn']}.", "",
             f"- **Precision:** {pct(s['precision'])} (of the imports held, how many were seeded anomalies)",
             f"- **Recall:** {pct(s['recall'])} (of the seeded anomalies, how many were held)", "",
             "| Anomaly kind | Held / seeded |", "|---|---|"]
    lines += [f"| {k} | {h} / {n} |" for k, (h, n) in s["by_kind"].items()]
    lines += ["", "`mix_shift` changes which airline quotes, not the lowest fare, so a z-score on the "
                  "lowest fare is not expected to catch it."]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n")
    print(f"wrote {args.out}: precision {pct(s['precision'])}, recall {pct(s['recall'])}, by kind {s['by_kind']}")


if __name__ == "__main__":
    main()
