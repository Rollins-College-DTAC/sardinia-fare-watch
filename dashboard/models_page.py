"""Models (MoE) page: which expert handled which task, when, why, and at what cost."""

import pandas as pd
import streamlit as st

from dashboard import charts, data, ui

CALLS_SQL = "SELECT * FROM model_usage_log WHERE (? OR step != 'evaluate') ORDER BY rowid DESC LIMIT 3000"


def render() -> None:
    st.title("Models (MoE)")
    st.caption("The router picks one expert per task: Jev classifies, Claude Haiku extracts, Sonnet takes "
               "unsure extractions and explains holds, and rules take over when keys, budget or the kill "
               "switch say so. Every call is one row in model_usage_log.")
    conn = ui.connect_or_stop()
    include_eval = st.toggle("Include gold-set evaluation calls", value=False)
    calls = data.rows(conn, CALLS_SQL, (include_eval,))
    if not calls:
        st.info("No model calls logged yet.")
        return
    df = pd.DataFrame(calls)
    st.altair_chart(charts.swimlane(calls), width="stretch")
    left, right = st.columns(2)
    left.altair_chart(charts.task_expert(calls), width="stretch")
    with right:
        st.subheader("Per expert")
        summary = df.groupby("expert").agg(
            calls=("call_id", "count"), failed=("outcome", lambda o: int((o == "failed").sum())),
            avg_latency_ms=("latency_ms", "mean"), avg_confidence=("confidence", "mean"),
            tokens=("input_tokens", "sum"), cost_usd=("estimated_cost_usd", "sum")).reset_index()
        summary["tokens"] += df.groupby("expert")["output_tokens"].sum().values
        st.dataframe(summary.round({"avg_latency_ms": 0, "avg_confidence": 2, "cost_usd": 4}),
                     hide_index=True, width="stretch")
    st.subheader("Why each route was chosen")
    reasons = df.groupby(["task", "expert", "route_reason"]).size().reset_index(name="calls") \
        .sort_values("calls", ascending=False)
    st.dataframe(reasons.head(25), hide_index=True, width="stretch")
    ui.how_calculated(queries=[{"sql_text": CALLS_SQL, "params_json": f"[{include_eval}]",
                                "rows_affected": len(calls)}],
                      note="Cost = input tokens × input price + output tokens × output price, "
                           "with prices per million tokens from config.toml.")
