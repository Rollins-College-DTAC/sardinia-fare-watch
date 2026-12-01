import csv
import json
import random
import sys

import pytest

from agent import experts, rules
from agent.db import Run, connect
from agent.experts import Reply
from agent.config import load_config
from generator.generate import make_records
from scripts import evaluate, make_gold_set
from scripts.evaluate import load_gold, report, run_expert, score_classification, score_extraction


def test_generator_truth_matches_what_the_record_says():
    rng = random.Random(7)
    for index in range(20):
        truth = []
        records, _, _ = make_records(index, rng, None, truth)
        by_id = {t["quote_id"]: t for t in truth}
        for record in records:
            q, t = rules.extract(record), by_id[record["quote_id"]]
            assert (q.airline, q.stops, q.price_amount, q.price_currency) == \
                (t["airline"], t["stops"], t["price_amount"], t["price_currency"])
            assert q.depart_date.isoformat() == t["depart_date"]


@pytest.fixture
def gold_csv(tmp_path):
    path = tmp_path / "gold_set.csv"
    make_gold_set.write(make_gold_set.pick(make_gold_set.candidates(2026), 2026), path)
    return path


def test_gold_set_meets_minimums_and_never_overwrites_labels(gold_csv, monkeypatch):
    with gold_csv.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 50 and len({r["quote_id"] for r in rows}) == 50
    assert all(r["category"] == r["urgency"] == r["injection"] == "" for r in rows)
    assert sum(r["shape"] == "json" for r in rows) >= 20
    monkeypatch.setattr(sys, "argv", ["make_gold_set", "--out", str(gold_csv)])
    with pytest.raises(SystemExit, match="already exists"):
        make_gold_set.main()


def test_evaluate_refuses_until_every_row_is_labeled(gold_csv):
    with pytest.raises(SystemExit, match="150 labels missing"):
        load_gold(gold_csv)


def label(path, wrong_id="G01"):
    """Label like the rules expert would, except one deliberately different category."""
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        c = rules.classify(json.loads(r["record_json"]))
        r["category"] = "other" if r["gold_id"] == wrong_id and c.category != "other" else \
            "layover" if r["gold_id"] == wrong_id else c.category
        r["urgency"], r["injection"] = str(c.urgency), "yes" if c.injection else "no"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def test_rules_scores_and_report(gold_csv, tmp_path):
    label(gold_csv)
    gold = load_gold(gold_csv)
    cfg = load_config()
    conn = connect(tmp_path)
    run = Run(conn, "eval-test", gold_csv.name)
    c = score_classification(run_expert(run, cfg, "rules", "classify", "rules_v1",
                                        evaluate.timed_rules(rules.classify), gold), gold)
    to_extract = [g for g in gold if not g["injection"]]
    e = score_extraction(run_expert(run, cfg, "rules", "extract", "rules_v1",
                                    evaluate.timed_rules(rules.extract), to_extract), to_extract)
    assert c["category_accuracy"] == 49 / 50 and c["misses"][0][0] == "G01"
    assert c["injection_recall"] == 1.0
    assert e["core_accuracy"] == 1.0 and e["invented"] == []
    logged = conn.execute("SELECT COUNT(*) FROM model_usage_log WHERE step = 'evaluate'").fetchone()[0]
    assert logged == len(gold) + len(to_extract)
    text = report({"rules": c}, {"rules": e}, {}, {"rules": evaluate.usage([], cfg, "rules")}, cfg, 50)
    assert "| rules | 98% |" in text and "PASS" in text
    conn.close()


def test_a_filled_in_unstated_value_counts_as_invented(gold_csv):
    label(gold_csv)
    g = next(x for x in load_gold(gold_csv) if x["truth"]["layover_minutes"] is None
             and not x["injection"])
    q = rules.extract(g["record"]).model_copy(update={"layover_minutes": 90})
    s = score_extraction([Reply(q)], [g])
    assert s["invented"] == [(g["gold_id"], "layover_minutes", "90")]
    assert s["fields"]["layover_minutes"] == 0


def test_jev_brier_score():
    gold = [{"category": "layover", "injection": False}]
    raw = {"answers": {"category": {"probabilities": {"layover": 1.0}}, "injection": {"noul": 0.0}}}
    assert evaluate.brier([Reply(None, raw=raw)], gold) == {"category": 0.0, "injection": 0.0}


def test_haiku_unsure_records_alone_go_to_sonnet(gold_csv, tmp_path, monkeypatch):
    label(gold_csv)
    cfg = load_config()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(evaluate, "connect", lambda: connect(tmp_path))
    monkeypatch.setattr(evaluate, "load_dotenv", lambda: None)  # never read the real .env
    calls = []

    def fake(model, system, user, schema):  # Haiku is unsure exactly where rules are
        calls.append(model)
        record = json.loads(user.split("\n")[1])
        if schema is not experts.FareQuote:
            return rules.classify(record), 300, 40
        return rules.extract(record), 500, 100

    monkeypatch.setattr(experts, "claude_parse", fake)
    monkeypatch.setattr(sys, "argv", ["evaluate", "--gold", str(gold_csv), "--out", str(tmp_path)])
    evaluate.main()
    unsure = [g for g in load_gold(gold_csv)
              if not g["injection"] and rules.extract(g["record"]).confidence == "low"]
    assert 0 < calls.count(cfg["models"]["escalate"]) == len(unsure) < 50
    text = (tmp_path / "results_v1.md").read_text()
    assert f"{cfg['models']['extract']} → {cfg['models']['escalate']}" in text
    assert (tmp_path / "predictions_v1.csv").exists()
