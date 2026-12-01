"""Analytics page: the four chosen methods, the forecast, and how well the trigger works."""

import csv
import os
from pathlib import Path

import streamlit as st

from dashboard import charts, data, ui
from scripts.trigger_report import score

IMPORTS_SQL = "SELECT rowid AS seq, file_name, lowest_fare_usd, status FROM imports WHERE lowest_fare_usd IS NOT NULL ORDER BY rowid"


def generator_truth() -> dict[str, str] | None:
    """generator_log.csv: next to the data in cloud mode, else GENERATOR_LOG or the repo root."""
    candidates = [Path(os.environ["GENERATOR_LOG"])] if os.environ.get("GENERATOR_LOG") else []
    candidates += [data.resolve_dir() / "generator_log.csv", Path("generator_log.csv")]
    path = next((p for p in candidates if p.exists()), None)
    if path is None:
        return None
    with path.open(newline="") as f:
        return {r["file_name"]: r["anomaly_kind"] for r in csv.DictReader(f) if r["kind"] == "import"}


def trigger_section(conn) -> None:
    st.subheader("Anomaly trigger: |z| > 3")
    decided = data.rows(conn, "SELECT i.file_name, d.fired, d.statistic FROM decision_log d"
                              " JOIN imports i ON i.run_id = d.run_id WHERE d.rule = 'anomaly'")
    c = st.columns(4)
    c[0].metric("Imports decided", len(decided))
    c[1].metric("Held", sum(d["fired"] for d in decided))
    truth = generator_truth()
    if truth:
        s = score(truth, {d["file_name"]: bool(d["fired"]) for d in decided})
        c[2].metric("Precision", "–" if s["precision"] is None else f"{s['precision']:.0%}")
        c[3].metric("Recall", "–" if s["recall"] is None else f"{s['recall']:.0%}")
        st.caption("Against the anomalies the generator seeded (generator_log.csv). Held / seeded by kind: " +
                   ", ".join(f"{k} {h}/{n}" for k, (h, n) in s["by_kind"].items()) +
                   ". mix_shift changes the airline mix, not the lowest fare, so z-score is not expected to catch it.")
    else:
        c[2].caption("Precision and recall need generator_log.csv (set GENERATOR_LOG).")
    ui.how_calculated(note=r"Each import's lowest fare is compared with the last 60 published imports. "
                           r"Precision = TP / (TP + FP); recall = TP / (TP + FN). The Live run page shows "
                           r"the formula with values for any single import.")


def render() -> None:
    st.title("Analytics")
    st.caption("Recomputed on the gold views (published or released imports) after every import.")
    conn = ui.connect_or_stop()
    imports = data.rows(conn, IMPORTS_SQL)
    if imports:
        st.altair_chart(charts.lowest_fare(imports), width="stretch")
    trigger_section(conn)

    run_id, stats = ui.latest_stats(conn)
    if not run_id:
        st.info("No statistics yet: they start after the first published import.")
        return
    stats = {k: ui.with_extras(v) for k, v in stats.items()}
    queries = data.sql_for(conn, run_id, "analyze")
    quotes_sql = [q for q in queries if "gold_quotes" in q["sql_text"]]
    imports_sql = [q for q in queries if "gold_imports" in q["sql_text"]]

    st.subheader("1. Average fare with 95% confidence intervals")
    cis = [s for m, s in stats.items() if m.startswith("mean with 95% CI")]
    if cis:
        st.altair_chart(charts.mean_ci(cis), width="stretch")
        ui.how_calculated(cis[0], quotes_sql, note="Shown for the first group; every group uses the same formula.")

    st.subheader("2. Hypothesis test: are 1-stop and 2-stop fares different?")
    t = next((s for m, s in stats.items() if m.startswith("Welch")), None)
    if t:
        st.markdown(f"H0: 1-stop and 2-stop quotes have the same average fare. {t['interpretation']}")
        ui.how_calculated(t, quotes_sql)
    else:
        st.caption("Needs at least two 1-stop and two 2-stop quotes.")

    st.subheader("3. Regression: lowest fare vs days to departure")
    reg = next((s for m, s in stats.items() if m.startswith("regression")), None)
    if reg:
        pairs = [(r["days_to_departure"], r["lowest_fare_usd"]) for r in data.rows(
            conn, "SELECT days_to_departure, lowest_fare_usd FROM gold_imports"
                  " WHERE days_to_departure IS NOT NULL AND lowest_fare_usd IS NOT NULL")]
        st.altair_chart(charts.regression(pairs, reg), width="stretch")
        ui.how_calculated(reg, imports_sql)
    else:
        st.caption("Needs published imports from at least two different search days.")

    st.subheader("4. Forecast of the next lowest fare")
    fc = next((s for m, s in stats.items() if m.startswith("forecast: ")), None)
    bt = next((s for m, s in stats.items() if m.startswith("forecast backtest")), None)
    if fc:
        series = [r["lowest_fare_usd"] for r in data.rows(
            conn, "SELECT lowest_fare_usd FROM gold_imports WHERE lowest_fare_usd IS NOT NULL ORDER BY seq")]
        st.altair_chart(charts.forecast(series, fc), width="stretch")
        st.markdown(fc["interpretation"])
        ui.how_calculated(fc, imports_sql)
        if bt:
            c = st.columns(2)
            c[0].metric("Forecast MAE", f"${bt['inputs']['MAE_ets']:,.0f}",
                        delta=f"{bt['inputs']['MAE_ets'] - bt['inputs']['MAE_naive']:,.0f} vs naive",
                        delta_color="inverse")
            c[1].metric("Forecast MAPE", f"{bt['inputs']['MAPE_ets']:.1f}%",
                        delta=f"{bt['inputs']['MAPE_ets'] - bt['inputs']['MAPE_naive']:.1f} pts vs naive",
                        delta_color="inverse")
            ui.how_calculated(bt)
    else:
        st.caption("The forecast starts once 24 imports are published (about three weekly cycles).")
