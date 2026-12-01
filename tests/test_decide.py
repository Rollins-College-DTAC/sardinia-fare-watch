import math
import random
from datetime import datetime

import numpy as np
import pytest
from scipy import stats as st
from tinydb import TinyDB

from agent import etl, experts, stats
from agent.config import load_config
from agent.db import Run, connect
from agent.decide import explain
from agent.enrich import enrich_file
from agent.load import load_file
from agent.schemas import Explanation
from generator.generate import write_import
from scripts.release import decide_hold
from scripts.trigger_report import score


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(etl, "SETTLE_SECONDS", 0)
    dirs = {name: tmp_path / name for name in ("inbox", "data", "processed", "quarantine")}
    conn = connect(dirs["data"])
    yield conn, dirs
    conn.close()


def write(dirs, index, anomaly=None):
    return write_import(dirs["inbox"], dirs["data"] / "generator_log.csv",
                        datetime(2026, 12, 1, 14, index), random.Random(index), index=index, anomaly=anomaly)


def scan(conn, dirs):
    etl.scan_inbox(conn, dirs["inbox"], dirs["data"], dirs["processed"], dirs["quarantine"])


def status(conn, path):
    return conn.execute("SELECT status FROM imports WHERE file_name = ?", (path.name,)).fetchone()[0]


# Decide and Act: the Milestone 4 "done when"

def test_seeded_drop_is_held_until_a_person_releases_it(env):
    conn, dirs = env
    for i in range(14):
        write(dirs, i)
    drop = write(dirs, 14, anomaly="drop")
    normal = write(dirs, 15)
    scan(conn, dirs)

    assert status(conn, drop) == "held" and status(conn, normal) == "published"
    z, fired, action = conn.execute(
        "SELECT d.statistic, d.fired, d.action FROM decision_log d JOIN imports i ON i.run_id = d.run_id"
        " WHERE i.file_name = ?", (drop.name,)).fetchone()
    assert z < -3 and fired == 1 and action == "hold_and_alert"
    assert conn.execute("SELECT kind, status FROM incident_log WHERE kind = 'anomaly'").fetchall() == \
        [("anomaly", "open")]
    gold = {f for (f,) in conn.execute("SELECT file_name FROM gold_imports")}
    assert drop.name not in gold and normal.name in gold
    assert conn.execute("SELECT formula_latex FROM stats_log WHERE method = 'z-score' LIMIT 1").fetchone()[0] \
        == r"z = \frac{x - \bar{x}}{s}"

    decide_hold(conn, drop.name, by="Chris")
    assert status(conn, drop) == "released"
    assert conn.execute("SELECT status, decided_by FROM incident_log WHERE kind = 'anomaly'").fetchone() == \
        ("released", "Chris")
    assert drop.name in {f for (f,) in conn.execute("SELECT file_name FROM gold_imports")}
    with pytest.raises(SystemExit, match="no held import"):
        decide_hold(conn, drop.name, by="Chris")  # already decided


def test_a_rejected_import_stays_out_of_gold_but_is_kept(env):
    conn, dirs = env
    for i in range(12):
        write(dirs, i)
    spike = write(dirs, 12, anomaly="spike")
    scan(conn, dirs)
    assert status(conn, spike) == "held"
    decide_hold(conn, spike.name, by="Chris", reject=True)
    assert status(conn, spike) == "rejected"
    assert spike.name not in {f for (f,) in conn.execute("SELECT file_name FROM gold_imports")}
    assert conn.execute("SELECT COUNT(*) FROM quotes q JOIN imports i ON q.run_id = i.run_id"
                        " WHERE i.file_name = ?", (spike.name,)).fetchone()[0] > 0


def test_held_import_is_explained_by_sonnet_through_the_router(tmp_path, monkeypatch):
    cfg = load_config()
    conn = connect(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    seen = {}

    def fake(model, system, user, schema):
        seen["model"], seen["user"] = model, user
        return Explanation(explanation="The lowest fare is far below recent imports."), 200, 30

    monkeypatch.setattr(experts, "claude_parse", fake)
    z = stats.zscore(600, [1200, 1210, 1190, 1205, 1195], 3)
    text, expert = explain(Run(conn, "r1", "f.csv"), cfg, z)
    assert expert == seen["model"] == cfg["models"]["explain"]
    assert text.startswith("The lowest fare") and '"x": 600' in seen["user"]
    assert conn.execute("SELECT task, expert FROM model_usage_log").fetchone() == ("explain", cfg["models"]["explain"])
    conn.close()


def test_explanation_falls_back_to_a_template_without_keys(tmp_path):
    conn = connect(tmp_path)
    z = stats.zscore(600, [1200, 1210, 1190, 1205, 1195], 3)
    text, expert = explain(Run(conn, "r1", "f.csv"), load_config(), z)
    assert expert == "rules" and "standard deviations below" in text
    conn.close()


# Load

def test_load_converts_euros_in_code_and_skips_duplicate_rows(tmp_path):
    cfg = load_config()
    conn, raw = connect(tmp_path), TinyDB(tmp_path / "raw.json")
    run = Run(conn, "r1", "f.csv")
    eur = {"quote_id": "Q-1", "airline": "AZ", "route": "MCO-FCO-CAG", "stops": "1",
           "depart_date": "2026-12-20", "return_date": "2027-01-04", "price": "€920",
           "search_date": "2026-09-01", "notes": ""}
    usd = {**eur, "quote_id": "Q-2", "price": "$1,500.00"}
    enrich_file(run, [eur, usd, dict(usd)], raw, cfg)
    assert load_file(run, raw, cfg) == 1000.0  # €920 / 0.92
    rows = conn.execute("SELECT quote_id, price_usd, days_to_departure FROM quotes ORDER BY quote_id").fetchall()
    assert rows == [("Q-1", 1000.0, 110), ("Q-2", 1500.0, 110)]
    raw.close()
    conn.close()


# Statistics match hand or library values

def test_statistics_match_reference_values():
    z = stats.zscore(130, [100, 110, 120], 3)
    assert z["result"] == 2.0 and z["inputs"][r"\bar{x}"] == 110 and z["inputs"]["s"] == 10

    values = [1100, 1180, 1240, 1150, 1210]
    ci = stats.mean_ci(values, "test")
    lo, hi = st.t.interval(0.95, len(values) - 1, loc=np.mean(values), scale=st.sem(values))
    assert ci["ci"] == [round(lo, 2), round(hi, 2)]

    t = stats.welch_t([1300, 1320, 1310, 1290], [1200, 1230, 1210, 1220], "1-stop", "2-stop")
    assert t["p_value"] < 0.05 and "differ" in t["interpretation"]

    days = list(range(10, 60))
    reg = stats.regression(days, [1700 - 6 * d for d in days], "days to departure", "fare")
    assert reg["inputs"][r"\beta_1"] == -6.0 and reg["result"] == -1.0


def test_forecast_beats_naive_on_a_trend_with_a_weekly_cycle():
    rng = np.random.default_rng(3)
    y = [1050 + 6 * i + 80 * math.sin(2 * math.pi * i / 7) + rng.normal(0, 20) for i in range(42)]
    fc, bt = stats.forecast(y)
    lo, hi = fc["interval"]
    assert lo < fc["result"] < hi
    assert bt["inputs"]["MAE_ets"] < bt["inputs"]["MAE_naive"]


def test_trigger_precision_and_recall():
    truth = {"a": "drop", "b": "", "c": "mix_shift", "d": "", "e": "spike"}
    fired = {"a": True, "b": True, "c": False, "d": False, "e": True}
    s = score(truth, fired)
    assert (s["tp"], s["fp"], s["fn"]) == (2, 1, 1)
    assert s["precision"] == 2 / 3 and s["recall"] == 2 / 3
    assert s["by_kind"] == {"drop": (1, 1), "mix_shift": (0, 1), "spike": (1, 1)}
