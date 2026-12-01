"""Governance page: gold-set scores, calibration, spend vs budget, review queue, incidents, kill switch."""

import csv
import json
import os
from datetime import date

import pandas as pd
import streamlit as st

from agent.config import load_config
from dashboard import charts, data, ui

EVAL = ui.ROOT / "docs" / "eval"
DOCS = ["README.md", "docs/eval/how_to_label.md", "docs/eval/results_v2.md", "docs/trigger_report.md",
        "docs/ai-use-policy.md", "docs/system-card.md", "docs/risk-register.md"]
BINS = [(0, 0.5), (0.5, 0.7), (0.7, 0.9), (0.9, 1.01)]


def calibration_bins(tag: str) -> list[dict]:
    """Bin each classifier's stated confidence on the gold set and compare with how often it was right."""
    gold_path, pred_path = ui.ROOT / "eval" / "gold_set.csv", EVAL / f"predictions_{tag}.csv"
    if not (gold_path.exists() and pred_path.exists()):
        return []
    with gold_path.open(newline="") as f:
        labels = {r["gold_id"]: r["category"] for r in csv.DictReader(f)}
    by_expert: dict[str, list] = {}
    with pred_path.open(newline="") as f:
        for r in csv.DictReader(f):
            if r["task"] == "classify" and r["answer_json"] != "failed" and labels.get(r["gold_id"]):
                a = json.loads(r["answer_json"])
                by_expert.setdefault(r["expert"], []).append(
                    (a["category_confidence"], a["category"] == labels[r["gold_id"]]))
    out = []
    for expert, pairs in by_expert.items():
        for lo, hi in BINS:
            inside = [(c, ok) for c, ok in pairs if lo <= c < hi]
            if inside:
                out.append({"expert": expert, "n": len(inside),
                            "confidence": round(sum(c for c, _ in inside) / len(inside), 3),
                            "accuracy": round(sum(ok for _, ok in inside) / len(inside), 3)})
    return out


def summary_tables(text: str) -> list[tuple[str, str]]:
    """The Classification and Extraction summary tables (the ones that start with '| Expert |')."""
    out, lines = [], text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| Expert |"):
            title = next(l.lstrip("# ") for l in reversed(lines[:i]) if l.startswith("## "))
            end = next((k for k, l in enumerate(lines[i:]) if not l.startswith("|")), len(lines) - i)
            out.append((title, "\n".join(lines[i:i + end])))
    return out


def md_table(table: str) -> pd.DataFrame:
    lines = [l.strip().strip("|").split("|") for l in table.splitlines() if not l.startswith("|---")]
    return pd.DataFrame([[c.strip() for c in l] for l in lines[1:]], columns=[c.strip() for c in lines[0]])


def render() -> None:
    st.title("Governance")
    cfg = load_config(ui.ROOT / "config.toml")
    conn = ui.connect_or_stop()

    c = st.columns(4)
    kill = cfg["switches"]["kill_switch"]
    c[0].metric("Kill switch", "ON: rules only" if kill else "off")
    today = conn.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0), COALESCE(SUM(estimated_cost_usd), 0)"
                         " FROM model_usage_log WHERE called_at >= ?", (date.today().isoformat(),)).fetchone()
    cap = cfg["budget"]["max_tokens_per_day"]
    c[1].metric("Tokens today", f"{today[0]:,}", help=f"Daily cap {cap:,} (config.toml)")
    c[2].metric("Estimated cost today", f"${today[1]:.4f}")
    c[3].metric("Open incidents", conn.execute("SELECT COUNT(*) FROM incident_log WHERE status = 'open'").fetchone()[0])
    st.progress(min(today[0] / cap, 1.0), text=f"{today[0] / cap:.1%} of today's token budget")

    st.subheader("Gold-set scores")
    results = sorted(EVAL.glob("results_v*.md"))
    if results:
        latest = results[-1]
        tag = latest.stem.removeprefix("results_")
        for title, table in summary_tables(latest.read_text()):
            st.markdown(f"**{title}**")
            st.dataframe(md_table(table), hide_index=True, width="stretch")
        with st.expander(f"Full results: {latest.name}", expanded=False):
            st.markdown(latest.read_text())
        bins = calibration_bins(tag)
        if bins:
            st.altair_chart(charts.calibration(bins), width="content")
            st.caption("Points on the dashed line are perfectly calibrated. Jev's Brier score is in the full results.")
    else:
        st.caption("No gold-set results yet: `uv run python -m scripts.evaluate`.")

    st.subheader("Spend by day and expert")
    spend = pd.DataFrame(data.rows(conn, "SELECT substr(called_at, 1, 10) AS day, expert,"
                                         " SUM(input_tokens + output_tokens) AS tokens,"
                                         " ROUND(SUM(estimated_cost_usd), 4) AS cost_usd, COUNT(*) AS calls"
                                         " FROM model_usage_log GROUP BY day, expert ORDER BY day DESC"))
    st.dataframe(spend, hide_index=True, width="stretch")

    left, right = st.columns(2)
    with left:
        st.subheader("Review queue (open)")
        st.dataframe(data.rows(conn, "SELECT file_name, quote_id, reason, created_at FROM review_queue"
                                     " WHERE status = 'open' ORDER BY rowid DESC"), hide_index=True, width="stretch")
    with right:
        st.subheader("Incidents")
        status = st.segmented_control("Status", ["open", "released", "rejected", "all"], default="open")
        st.dataframe(data.rows(conn, "SELECT kind, status, detail, decided_by, opened_at, closed_at FROM incident_log"
                                     " WHERE (? = 'all' OR status = ?) ORDER BY rowid DESC",
                               (status or "all", status or "all")), hide_index=True, width="stretch")

    st.subheader("Documents")
    st.markdown("\n".join(f"- [{d}]({ui.REPO_URL}/{d})" for d in DOCS if (ui.ROOT / d).exists())
                + "\n\nGovernance docs (AI use policy, system card, risk register) arrive in Milestone 7.")
