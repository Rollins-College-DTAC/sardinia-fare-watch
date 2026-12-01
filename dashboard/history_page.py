"""Pipeline history page: step durations and row counts over recent runs."""

from datetime import datetime

import pandas as pd
import streamlit as st

from dashboard import charts, data, ui

RUNS_SQL = ("SELECT * FROM run_log WHERE run_id IN (SELECT run_id FROM run_log WHERE step = 'detect'"
            " ORDER BY rowid DESC LIMIT 30) AND step != 'release' ORDER BY rowid")


def seconds(row: dict) -> float:
    if not row["finished_at"]:
        return 0.0
    return (datetime.fromisoformat(row["finished_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds()


def render() -> None:
    st.title("Pipeline history")
    conn = ui.connect_or_stop()
    rows = data.rows(conn, RUNS_SQL)
    if not rows:
        st.info("No runs yet.")
        return
    for r in rows:
        r["seconds"] = seconds(r)
    st.altair_chart(charts.step_durations(rows), width="stretch")
    df = pd.DataFrame(rows)
    per_run = df.groupby(["run_id", "file_name"], sort=False).agg(
        started=("started_at", "min"), steps=("step", "count"), seconds=("seconds", "sum"),
        rows_landed=("rows_out", lambda s: s.iloc[1] if len(s) > 1 else None),
        warnings=("status", lambda s: int((s == "warning").sum())),
        failed=("status", lambda s: int((s == "failed").sum()))).reset_index()
    st.subheader("Runs (newest last)")
    st.dataframe(per_run.drop(columns="run_id").round({"seconds": 2}), hide_index=True, width="stretch")
    pick = st.selectbox("Log rows for run", per_run.run_id[::-1],
                        format_func=dict(zip(per_run.run_id, per_run.file_name)).get)
    st.dataframe(df[df.run_id == pick][["step", "status", "message", "rows_in", "rows_out", "rows_rejected",
                                        "started_at", "finished_at"]], hide_index=True, width="stretch")
    sql_counts = data.rows(conn, "SELECT step, COUNT(*) AS statements, SUM(duration_ms) AS ms FROM sql_log"
                                 " WHERE run_id = ? GROUP BY step", (pick,))
    st.caption("SQL statements logged for this run: " +
               ", ".join(f"{s['step']} {s['statements']}" for s in sql_counts))
    ui.how_calculated(queries=[{"sql_text": RUNS_SQL, "params_json": "[]", "rows_affected": len(rows)}],
                      note="Duration = finished_at − started_at for each run_log row.")
