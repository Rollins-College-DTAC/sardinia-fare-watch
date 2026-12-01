"""Data page: the clean (silver) quotes, data-quality numbers and import rate."""

import pandas as pd
import streamlit as st

from dashboard import data, ui

QUOTES_SQL = ("SELECT q.*, i.status AS import_status FROM quotes q JOIN imports i ON i.run_id = q.run_id"
              " ORDER BY q.loaded_at DESC LIMIT 5000")
FIELDS = ["airline", "stops", "price_usd", "layover_minutes", "checked_bags", "days_to_departure"]


def render() -> None:
    st.title("Data")
    st.caption("Clean rows in SQLite after redaction, classification, extraction and validation. "
               "All data is simulated.")
    conn = ui.connect_or_stop()
    one = lambda sql: conn.execute(sql).fetchone()[0]
    c = st.columns(5)
    c[0].metric("Imports loaded", one("SELECT COUNT(*) FROM imports"))
    c[1].metric("Quotes in SQLite", one("SELECT COUNT(*) FROM quotes"))
    c[2].metric("Duplicate files skipped", one("SELECT COUNT(*) FROM run_log WHERE step = 'detect' AND status = 'warning'"))
    c[3].metric("Records quarantined", one("SELECT COUNT(*) FROM incident_log WHERE kind IN ('injection', 'failure')"))
    c[4].metric("Open review items", one("SELECT COUNT(*) FROM review_queue WHERE status = 'open' AND quote_id IS NOT NULL"))

    df = pd.DataFrame(data.rows(conn, QUOTES_SQL))
    if df.empty:
        st.info("No quotes loaded yet.")
        return
    f = st.columns(4)
    airlines = f[0].multiselect("Airline", sorted(df.airline.dropna().unique()))
    stops = f[1].multiselect("Stops", sorted(df.stops.dropna().unique()))
    status = f[2].multiselect("Import status", sorted(df.import_status.unique()))
    gold_only = f[3].toggle("Gold only (published or released)")
    view = df
    if airlines:
        view = view[view.airline.isin(airlines)]
    if stops:
        view = view[view.stops.isin(stops)]
    if status:
        view = view[view.import_status.isin(status)]
    if gold_only:
        view = view[view.import_status.isin(["published", "released"])]
    st.dataframe(view[["file_name", "quote_id", "airline", "stops", "price_amount", "price_currency", "price_usd",
                       "days_to_departure", "layover_minutes", "layover_airport", "checked_bags", "category",
                       "urgency", "classify_expert", "extract_expert", "review_status", "import_status"]],
                 hide_index=True, width="stretch", height=320)
    st.caption(f"{len(view)} of {len(df)} most recent quotes. price_usd is computed in code: EUR ÷ 0.92.")
    ui.how_calculated(queries=[{"sql_text": QUOTES_SQL, "params_json": "[]", "rows_affected": len(df)}])

    left, right = st.columns(2)
    with left:
        st.subheader("Data quality")
        missing = pd.DataFrame({"field": FIELDS, "missing %": [round(100 * df[f].isna().mean(), 1) for f in FIELDS]})
        st.dataframe(missing, hide_index=True, width="stretch")
        st.caption("Missing = the record did not state it (or it was blank). Layover and bags are often unstated.")
    with right:
        st.subheader("Imports per minute")
        per_min = pd.DataFrame(data.rows(conn, "SELECT substr(loaded_at, 1, 16) AS minute, COUNT(*) AS imports"
                                               " FROM imports GROUP BY minute ORDER BY minute"))
        st.bar_chart(per_min.set_index("minute"), height=240)
