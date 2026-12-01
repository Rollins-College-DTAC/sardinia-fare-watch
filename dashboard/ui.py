"""Small helpers shared by the dashboard pages."""

import math
from pathlib import Path

import streamlit as st

from dashboard import data

ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/Rollins-College-DTAC/sardinia-fare-watch/blob/main"


def connect_or_stop():
    conn = data.connect()
    if conn is None:
        st.info("No data yet. Start the generator and the agent:\n\n"
                "`uv run python -m generator.generate --minutes 10` and `uv run python -m agent.run`")
        st.stop()
    return conn


def plugged_in(inputs: dict) -> str:
    return r",\quad ".join(f"{k} = {v}" for k, v in inputs.items())


def how_calculated(stat: dict | None = None, queries: list[dict] = (), note: str = "") -> None:
    with st.expander("How this was calculated"):
        if note:
            st.markdown(note)
        if stat:
            st.latex(stat["formula_latex"])
            st.latex(plugged_in(stat["inputs"]))
            st.markdown(stat["interpretation"])
        for q in queries:
            st.code(q["sql_text"], language="sql")
            st.caption(f"parameters: {q['params_json']} · {q['rows_affected']} rows")


def latest_stats(conn, step: str = "analyze") -> tuple[str | None, dict[str, dict]]:
    """The newest run's stats for a step, keyed by method."""
    last = data.rows(conn, "SELECT run_id FROM stats_log WHERE step = ? ORDER BY rowid DESC LIMIT 1", (step,))
    if not last:
        return None, {}
    run_id = last[0]["run_id"]
    found = {}
    for s in data.stats_for(conn, run_id, step):
        found[s["method"]] = s
    return run_id, found


def with_extras(stat: dict) -> dict:
    """Rebuild the intervals from the logged inputs (stats_log keeps inputs, not intervals)."""
    i = stat["inputs"]
    if stat["method"].startswith("mean with 95% CI"):
        half = i["t"] * i["s"] / math.sqrt(i["n"])
        stat["ci"] = [i[r"\bar{x}"] - half, i[r"\bar{x}"] + half]
    elif stat["method"].startswith("forecast: "):
        y, sigma = i[r"\hat{y}_{t+1}"], i[r"\hat{\sigma}_1"]
        stat["interval"] = [y - 1.96 * sigma, y + 1.96 * sigma]
    return stat


def sql_for(conn, run_id: str, step: str, contains: str = "") -> list[dict]:
    return [q for q in data.sql_for(conn, run_id, step) if contains in q["sql_text"]]
