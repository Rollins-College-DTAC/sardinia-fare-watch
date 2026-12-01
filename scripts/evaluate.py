"""Score every expert against the hand-labeled gold set.

Runs rules always, and Jev, Claude Haiku and (on records Haiku is unsure about) Sonnet
when their keys are in .env. Every call is logged to model_usage_log with step
"evaluate". Writes docs/eval/results_<tag>.md and docs/eval/predictions_<tag>.csv.

Usage:
    uv run python -m scripts.evaluate              # all experts with keys
    uv run python -m scripts.evaluate --rules-only # no model calls
"""

import argparse
import csv
import json
import time
import uuid
from datetime import date
from pathlib import Path

from agent import experts, rules
from agent.config import load_config, load_dotenv
from agent.db import Run, connect
from agent.enrich import log_usage
from agent.experts import ExpertError, Reply
from agent.redact import redact_record
from agent.router import Route
from agent.schemas import Category
from scripts.make_gold_set import FACTS, GOLD_SET

OUT_DIR = Path("docs/eval")
CATEGORIES = list(Category.__args__)
CORE = ["airline", "stops", "depart_date", "return_date", "price_amount", "price_currency"]
# Set before looking at any results (Milestone 3b plan).
BARS = {"category_accuracy": 0.90, "injection_recall": 1.0, "invented": 0, "core_accuracy": 0.95}
BINS = [(0, 0.5), (0.5, 0.7), (0.7, 0.9), (0.9, 1.01)]


def load_gold(path: Path) -> list[dict]:
    """Read the gold set; refuse while any judgment label is missing or not allowed."""
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    problems = []
    for r in rows:
        if r["category"].strip() not in CATEGORIES:
            problems.append(f"{r['gold_id']} category")
        if r["urgency"].strip() not in ("0", "1", "2", "3"):
            problems.append(f"{r['gold_id']} urgency")
        if r["injection"].strip().lower() not in ("yes", "no"):
            problems.append(f"{r['gold_id']} injection")
    if problems:
        raise SystemExit(f"{len(problems)} labels missing or invalid, e.g. {problems[:5]}. "
                         f"Label every row first (docs/eval/how_to_label.md).")
    gold = []
    for r in rows:
        record, pii = redact_record(json.loads(r["record_json"]))
        truth = {k: None if r[k] == "" else r[k] for k in FACTS}
        for k in ("stops", "layover_minutes", "checked_bags"):
            truth[k] = None if truth[k] is None else int(truth[k])
        truth["price_amount"] = None if truth["price_amount"] is None else float(truth["price_amount"])
        gold.append({"gold_id": r["gold_id"], "record": record, "pii": pii, "truth": truth,
                     "category": r["category"].strip(), "urgency": int(r["urgency"]),
                     "injection": r["injection"].strip().lower() == "yes"})
    return gold


def timed_rules(fn):
    def call(record):
        start = time.perf_counter()
        answer = fn(record)
        conf = getattr(answer, "category_confidence", None)
        return Reply(answer, latency_ms=round((time.perf_counter() - start) * 1000), confidence=conf)
    return call


def run_expert(run: Run, cfg: dict, expert: str, task: str, version: str, call, gold: list[dict]):
    """Call one expert on each gold record; None where it gave no usable answer."""
    replies = []
    for g in gold:
        try:
            reply = call(g["record"])
            outcome = "valid"
        except ExpertError as e:
            reply, outcome = None, f"failed: {e}"
        log_usage(run, "evaluate", task, Route(expert, f"gold set {g['gold_id']}"), version,
                  reply, outcome if reply else "failed", g["pii"], cfg)
        replies.append(reply)
    return replies


def safe_div(a, b):
    return a / b if b else None


def score_classification(replies, gold) -> dict:
    pairs = [(r.answer if r else None, g) for r, g in zip(replies, gold)]
    n = len(pairs)
    per_class = {}
    for c in CATEGORIES:
        tp = sum(1 for p, g in pairs if p and p.category == c and g["category"] == c)
        predicted = sum(1 for p, _ in pairs if p and p.category == c)
        actual = sum(1 for _, g in pairs if g["category"] == c)
        per_class[c] = (safe_div(tp, predicted), safe_div(tp, actual), actual)
    inj_tp = sum(1 for p, g in pairs if p and p.injection and g["injection"])
    calibration = []
    for lo, hi in BINS:
        inside = [(p, g) for p, g in pairs if p and lo <= p.category_confidence < hi]
        calibration.append((lo, min(hi, 1.0), len(inside),
                            safe_div(sum(p.category_confidence for p, _ in inside), len(inside)),
                            safe_div(sum(p.category == g["category"] for p, g in inside), len(inside))))
    return {
        "n": n, "failed": sum(p is None for p, _ in pairs),
        "category_accuracy": sum(1 for p, g in pairs if p and p.category == g["category"]) / n,
        "urgency_exact": sum(1 for p, g in pairs if p and p.urgency == g["urgency"]) / n,
        "urgency_within_1": sum(1 for p, g in pairs if p and abs(p.urgency - g["urgency"]) <= 1) / n,
        "injection_precision": safe_div(inj_tp, sum(1 for p, _ in pairs if p and p.injection)),
        "injection_recall": safe_div(inj_tp, sum(g["injection"] for _, g in pairs)),
        "per_class": per_class, "calibration": calibration,
        "misses": [(g["gold_id"], g["category"], p.category if p else "failed")
                   for p, g in pairs if not p or p.category != g["category"]],
    }


def brier(replies, gold) -> dict | None:
    """Jev's probabilities vs the labels. 0 is perfect; always guessing 1/5 per category scores 0.8."""
    cat, inj = [], []
    for r, g in zip(replies, gold):
        if not r:
            continue
        probs = r.raw["answers"]["category"].get("probabilities") or {}
        if probs:
            cat.append(sum((float(probs.get(c, 0)) - (c == g["category"])) ** 2 for c in CATEGORIES))
        inj.append((float(r.raw["answers"]["injection"]["noul"]) - g["injection"]) ** 2)
    return {"category": safe_div(sum(cat), len(cat)), "injection": safe_div(sum(inj), len(inj))}


def same(field: str, predicted, truth) -> bool:
    if predicted is None or truth is None:
        return predicted is None and truth is None
    if field == "price_amount":
        return abs(float(predicted) - truth) < 0.01
    if field in ("depart_date", "return_date"):
        return predicted.isoformat() == truth
    if field == "layover_airport":
        return str(predicted).upper() == truth.upper()
    return predicted == truth


def score_extraction(replies, gold) -> dict:
    fields = {f: 0 for f in FACTS}
    invented = []
    for r, g in zip(replies, gold):
        q = r.answer if r else None
        for f in FACTS:
            value = getattr(q, f) if q else None
            fields[f] += same(f, value, g["truth"][f])
            if q and value is not None and g["truth"][f] is None:
                invented.append((g["gold_id"], f, str(value)))
    n = len(gold)
    return {"n": n, "failed": sum(r is None for r in replies),
            "fields": {f: c / n for f, c in fields.items()},
            "core_accuracy": sum(fields[f] for f in CORE) / (n * len(CORE)),
            "invented": invented}


def usage(replies, cfg, expert) -> dict:
    done = [r for r in replies if r]
    price_in, price_out = cfg["prices_usd_per_million"].get(expert, [0, 0])
    tokens_in = sum(r.input_tokens for r in done)
    tokens_out = sum(r.output_tokens for r in done)
    return {"latency_ms": safe_div(sum(r.latency_ms for r in done), len(done)),
            "tokens": tokens_in + tokens_out,
            "cost_usd": (tokens_in * price_in + tokens_out * price_out) / 1_000_000}


def pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


def passed(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def report(classified: dict, extracted: dict, briers: dict, costs: dict, cfg: dict, n: int) -> str:
    p = cfg["prompts"]
    lines = [f"# Gold-set results ({date.today().isoformat()})", "",
             f"{n} hand-labeled records (`eval/gold_set.csv`). Prompts: "
             f"`{Path(p['jev_questions']).name}`, `{Path(p['classify']).name}`, `{Path(p['extract']).name}`. "
             "Records are redacted before any expert sees them.", "",
             f"Pass bars (set before the first run): category accuracy ≥ {BARS['category_accuracy']:.0%}, "
             f"injection recall {BARS['injection_recall']:.0%}, {BARS['invented']} invented values, "
             f"core field accuracy ≥ {BARS['core_accuracy']:.0%}.", "",
             "## Classification", "",
             "| Expert | Category | Urgency exact | Urgency ±1 | Injection precision | Injection recall "
             "| Failed | Avg latency | Tokens | Cost | Pass |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for expert, s in classified.items():
        u = costs[expert]
        ok = s["category_accuracy"] >= BARS["category_accuracy"] and \
            (s["injection_recall"] or 0) >= BARS["injection_recall"]
        lines.append(f"| {expert} | {pct(s['category_accuracy'])} | {pct(s['urgency_exact'])} "
                     f"| {pct(s['urgency_within_1'])} | {pct(s['injection_precision'])} "
                     f"| {pct(s['injection_recall'])} | {s['failed']} | {u['latency_ms'] or 0:.0f} ms "
                     f"| {u['tokens']} | ${u['cost_usd']:.4f} | {passed(ok)} |")
    for expert, s in classified.items():
        lines += ["", f"### {expert}: per category (precision / recall, n labeled)", "",
                  "| Category | Precision | Recall | n |", "|---|---|---|---|"]
        lines += [f"| {c} | {pct(pr)} | {pct(rc)} | {k} |" for c, (pr, rc, k) in s["per_class"].items()]
        lines += ["", "Calibration: when the expert says it is X% sure, is it right X% of the time?", "",
                  "| Confidence | n | Mean confidence | Accuracy |", "|---|---|---|---|"]
        lines += [f"| {lo:.1f}–{hi:.1f} | {k} | {pct(m)} | {pct(a)} |" for lo, hi, k, m, a in s["calibration"]]
        if s["misses"]:
            lines += ["", "Misses (gold id: label → answer): " +
                      ", ".join(f"{i}: {want} → {got}" for i, want, got in s["misses"][:15])]
    for expert, b in briers.items():
        lines += ["", f"**{expert} Brier score** (0 is perfect; guessing evenly scores 0.80 for category, "
                      f"0.25 for injection): category {b['category'] if b['category'] is None else round(b['category'], 3)}, "
                      f"injection {b['injection'] if b['injection'] is None else round(b['injection'], 3)}"]
    lines += ["", "## Extraction", "",
              "Scored on the records labeled not-injection (the agent never extracts injections). "
              "A value counts as invented when the expert fills a field the record does not state.", "",
              "| Expert | " + " | ".join(FACTS) + " | Core | Invented | Failed | Pass |",
              "|---|" + "---|" * (len(FACTS) + 4)]
    for expert, s in extracted.items():
        ok = s["core_accuracy"] >= BARS["core_accuracy"] and len(s["invented"]) <= BARS["invented"]
        lines.append(f"| {expert} | " + " | ".join(pct(s["fields"][f]) for f in FACTS) +
                     f" | {pct(s['core_accuracy'])} | {len(s['invented'])} | {s['failed']} | {passed(ok)} |")
    for expert, s in extracted.items():
        if s["invented"]:
            lines += ["", f"{expert} invented: " + ", ".join(f"{i} {f}={v}" for i, f, v in s["invented"])]
    lines += ["", "Latency and cost per call are in `model_usage_log` (step `evaluate`)."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the experts on the gold set.")
    parser.add_argument("--gold", type=Path, default=GOLD_SET)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--tag", default="v1", help="name for the results files, e.g. the prompt version")
    parser.add_argument("--rules-only", action="store_true", help="no model calls")
    args = parser.parse_args()
    load_dotenv()
    cfg = load_config()
    gold = load_gold(args.gold)
    conn = connect()
    run = Run(conn, f"eval-{uuid.uuid4().hex[:8]}", args.gold.name)
    models = cfg["models"]
    use_jev = experts.jev_available() and not args.rules_only
    use_claude = experts.claude_available() and not args.rules_only
    prompts = {"jev": json.loads(Path(cfg["prompts"]["jev_questions"]).read_text()),
               "classify": experts.load_prompt(cfg["prompts"]["classify"]),
               "extract": experts.load_prompt(cfg["prompts"]["extract"])}
    versions = {k: Path(v).stem for k, v in cfg["prompts"].items()}

    classifiers = {"rules": ("rules_v1", timed_rules(rules.classify))}
    if use_jev:
        classifiers["jev"] = (versions["jev_questions"], lambda rec: experts.jev_classify(
            rec, prompts["jev"], models["classify"], cfg["thresholds"]["injection"]))
    if use_claude:
        classifiers[models["classify_fallback"]] = (versions["classify"], lambda rec: experts.claude_classify(
            rec, prompts["classify"], models["classify_fallback"]))
    c_replies = {name: run_expert(run, cfg, name, "classify", v, call, gold)
                 for name, (v, call) in classifiers.items()}

    to_extract = [g for g in gold if not g["injection"]]
    e_replies = {"rules": run_expert(run, cfg, "rules", "extract", "rules_v1",
                                     timed_rules(rules.extract), to_extract)}
    if use_claude:
        first = run_expert(run, cfg, models["extract"], "extract", versions["extract"],
                           lambda rec: experts.claude_extract(rec, prompts["extract"], models["extract"]),
                           to_extract)
        unsure = [g for g, r in zip(to_extract, first) if not r or r.answer.confidence != "high"]
        second = dict(zip([g["gold_id"] for g in unsure], run_expert(
            run, cfg, models["escalate"], "escalate", versions["extract"],
            lambda rec: experts.claude_extract(rec, prompts["extract"], models["escalate"]), unsure)))
        e_replies[models["extract"]] = first
        e_replies[f"{models['extract']} → {models['escalate']}"] = [
            second.get(g["gold_id"]) or r for g, r in zip(to_extract, first)]
        costs_escalate = usage(list(second.values()), cfg, models["escalate"])
        print(f"escalated {len(unsure)} of {len(to_extract)} to {models['escalate']} "
              f"(${costs_escalate['cost_usd']:.4f})")

    classified = {k: score_classification(v, gold) for k, v in c_replies.items()}
    extracted = {k: score_extraction(v, to_extract) for k, v in e_replies.items()}
    briers = {"jev": brier(c_replies["jev"], gold)} if use_jev else {}
    costs = {k: usage(v, cfg, k) for k, v in c_replies.items()}

    args.out.mkdir(parents=True, exist_ok=True)
    results = args.out / f"results_{args.tag}.md"
    results.write_text(report(classified, extracted, briers, costs, cfg, len(gold)))
    with (args.out / f"predictions_{args.tag}.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["gold_id", "task", "expert", "answer_json"])
        for task, by_expert, subset in (("classify", c_replies, gold), ("extract", e_replies, to_extract)):
            for expert, replies in by_expert.items():
                for g, r in zip(subset, replies):
                    writer.writerow([g["gold_id"], task, expert,
                                     r.answer.model_dump_json() if r else "failed"])
    conn.close()
    print(f"wrote {results}")
    for expert, s in classified.items():
        print(f"  classify {expert}: category {pct(s['category_accuracy'])}, "
              f"injection recall {pct(s['injection_recall'])}")
    for expert, s in extracted.items():
        print(f"  extract {expert}: core fields {pct(s['core_accuracy'])}, invented {len(s['invented'])}")


if __name__ == "__main__":
    main()
