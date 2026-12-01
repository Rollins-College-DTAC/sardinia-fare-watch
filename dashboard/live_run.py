"""Live run page: flow chart of one run, a panel per step, and the hold banner."""

import hmac
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from dashboard import cloud, data
from dashboard.flow import STEPS, build_dot

ROOT = Path(__file__).resolve().parents[1]


def show_sql(queries: list[dict], limit: int = 3) -> None:
    for qr in queries[:limit]:
        st.code(qr["sql_text"], language="sql")
        st.caption(f"parameters: {qr['params_json']} · {qr['rows_affected']} rows · {qr['duration_ms']} ms")
    if len(queries) > limit:
        st.caption(f"…and {len(queries) - limit} more statements like these in sql_log")


def plugged_in(stat: dict) -> str:
    i = stat["inputs"]
    if stat["method"] == "z-score":
        return rf"z = \frac{{{i['x']} - {i[r'\bar{x}']}}}{{{i['s']}}} = {stat['result']}"
    return ", ".join(f"{k} = {v}" for k, v in i.items())


def usage_table(calls: list[dict], tasks: tuple[str, ...]) -> None:
    picked = [c for c in calls if c["task"] in tasks]
    if picked:
        st.dataframe(picked, hide_index=True, width="stretch")


def decide_hold(file_name: str, by: str, reject: bool) -> subprocess.CompletedProcess:
    """Same audited path as the command line: scripts/release.py does the write."""
    cmd = [sys.executable, "-m", "scripts.release", file_name, "--by", by] + (["--reject"] if reject else [])
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, env=os.environ.copy())


def alerts(conn) -> None:
    expected = cloud.secret("REVIEWER_PASSCODE")
    in_cloud = cloud.enabled()
    sent = st.session_state.setdefault("sent", {})
    held = data.held(conn)
    if not held:
        return
    st.error(f"**{len(held)} import{'s' if len(held) > 1 else ''} held** out of the gold views until a person "
             "releases or rejects {}. Nothing is deleted either way.".format("them" if len(held) > 1 else "it"))
    for h in held:
        z = f" · z = {h['z']:.2f} (threshold {h['threshold']:g})" if h["z"] is not None else ""
        with st.expander(f"⚠️ {h['file_name']} · lowest fare ${h['lowest_fare_usd']:,.2f}{z}",
                         expanded=len(held) == 1):
            st.markdown(h["detail"] or "")
            if h["file_name"] in sent:
                st.info(f"{sent[h['file_name']]} sent: waiting for review.yml to apply it (about a minute).")
                continue
            key = h["run_id"]
            name_col, code_col = st.columns(2)
            name = name_col.text_input("Your name", key=f"name-{key}")
            code = code_col.text_input("Reviewer passcode", type="password", key=f"code-{key}",
                                       disabled=expected is None)
            locked = in_cloud and expected is None  # a public app never lets anyone decide without a passcode
            rel_col, rej_col, _ = st.columns([1, 1, 3])
            release = rel_col.button("Release to gold", key=f"rel-{key}", type="primary", width="stretch",
                                     disabled=locked)
            reject = rej_col.button("Reject", key=f"rej-{key}", width="stretch", disabled=locked)
            if locked:
                st.caption("Decisions are off: set REVIEWER_PASSCODE in the app's Streamlit secrets.")
            elif expected is None:
                st.caption("No REVIEWER_PASSCODE is set, so anyone with this page can decide. "
                           "Set one in .env or Streamlit secrets before deploying.")
            if release or reject:
                if not name.strip():
                    st.warning("Enter your name so the decision is logged against it.")
                elif expected is not None and not hmac.compare_digest(code, expected):
                    st.warning("Wrong reviewer passcode.")
                elif in_cloud:
                    ok, message = cloud.dispatch_review(h["file_name"], "reject" if reject else "release",
                                                        name.strip())
                    if ok:
                        sent[h["file_name"]] = "Reject" if reject else "Release"
                        st.success(message)
                    else:
                        st.error(message)
                else:
                    result = decide_hold(h["file_name"], name.strip(), reject)
                    if result.returncode == 0:
                        st.success(result.stdout.strip() or "Done.")
                        st.rerun()
                    st.error(result.stderr.strip()[-500:] or "Release failed.")


def panel(conn, run_id: str, step: str, title: str, about: str, row: dict | None,
          calls: list[dict], file_name: str) -> None:
    status = row["status"] if row else "waiting"
    icon = {"ok": "✅", "warning": "⚠️", "failed": "❌", "running": "⏳"}.get(status, "⚪")
    with st.expander(f"{icon} {title}"):
        st.markdown(f"{about}  \n**File:** `{file_name}`")
        if not row:
            st.caption("This step has not run for this file.")
            return
        st.caption(f"{row['status']} · {row['message']} · rows in {row['rows_in']}, out {row['rows_out']},"
                   f" rejected {row['rows_rejected']} · {row['started_at']} → {row['finished_at']}")
        if step == "detect":
            st.markdown(f"SHA-256: `{row['file_sha256']}`")
        elif step == "classify":
            docs = data.enriched(run_id)
            if docs:
                st.dataframe([{"quote": d["quote_id"], "category": d["classification"]["category"],
                               "confidence": d["classification"]["category_confidence"],
                               "urgency": d["classification"]["urgency"],
                               "injection": d["classification"]["injection"],
                               "expert": d["classification"]["expert"]} for d in docs],
                             hide_index=True, width="stretch")
                with_probs = [d for d in docs if d["classification"].get("probabilities")]
                if with_probs:
                    pick = st.selectbox("Jev's probabilities for", [d["quote_id"] for d in with_probs],
                                        key=f"probs-{run_id}")
                    probs = next(d for d in with_probs if d["quote_id"] == pick)["classification"]["probabilities"]
                    st.bar_chart(probs, horizontal=True, height=180)
                    p_max, n = max(probs.values()), len(probs)
                    st.latex(r"\mathrm{confidence} = \frac{p_{\max} - 1/n}{1 - 1/n}"
                             rf" = \frac{{{p_max:.2f} - 1/{n}}}{{1 - 1/{n}}} = {(p_max - 1 / n) / (1 - 1 / n):.2f}")
            usage_table(calls, ("classify",))
        elif step == "extract":
            usage_table(calls, ("extract", "escalate"))
        elif step == "validate":
            docs = data.enriched(run_id)
            st.dataframe([{"quote": d["quote_id"], "status": d["status"], "reasons": "; ".join(d["reasons"]),
                           "personal values masked": d["pii_redacted"]} for d in docs],
                         hide_index=True, width="stretch")
        elif step == "decide":
            for s in data.stats_for(conn, run_id, "decide"):
                st.latex(s["formula_latex"])
                st.latex(plugged_in(s))
                st.markdown(f"{s['interpretation']} Threshold: |z| > {s['threshold']:g}.")
        elif step == "act":
            imp = data.import_row(conn, run_id)
            if imp:
                st.markdown(f"**Import status:** {imp['status']}"
                            + (f" (decided by {imp['decided_by']})" if imp["decided_by"] else ""))
            usage_table(calls, ("explain",))
            incidents = data.incidents(conn, run_id)
            if incidents:
                st.dataframe(incidents, hide_index=True, width="stretch")
        elif step == "analyze":
            for s in data.stats_for(conn, run_id, "analyze"):
                st.markdown(f"- **{s['method']}:** {s['interpretation']}")
        show_sql(data.sql_for(conn, run_id, step), limit=2 if step == "load" else 3)
        if step == "act":
            show_sql(data.sql_for(conn, run_id, "release"))


def replay(run_id: str, steps: dict[str, dict]) -> dict[str, dict]:
    """Reveal one more logged step on each refresh; start over when a new run arrives."""
    state = st.session_state.setdefault("replay", {"run_id": None, "shown": 0})
    if state["run_id"] != run_id:
        state.update(run_id=run_id, shown=0)
    state["shown"] = min(state["shown"] + 1, len(steps))
    shown = dict(list(steps.items())[:state["shown"]])
    if state["shown"] < len(steps):  # the step being replayed shows as running
        last = list(shown)[-1]
        shown[last] = {**shown[last], "status": "running"}
    return shown


def render() -> None:
    st.title("Live run")
    in_cloud = cloud.enabled()
    live = st.toggle("Replay the latest run" if in_cloud else "Live updates every 5 seconds", value=True)

    @st.fragment(run_every=(2 if in_cloud else 5) if live else None)
    def body():
        conn = data.connect()
        if conn is None:
            st.info("No data yet. Start the generator and the agent:\n\n"
                    "`uv run python -m generator.generate --minutes 10` and `uv run python -m agent.run`")
            return
        try:
            alerts(conn)
            runs = data.recent_runs(conn)
            if not runs:
                st.info("The agent has not processed a file yet.")
                return
            labels = {r["run_id"]: f"{r['file_name']} ({r['started_at']})" for r in runs}
            chosen = runs[0]["run_id"] if live else st.selectbox(
                "Run", list(labels), format_func=labels.get, key="run-pick")
            run = next(r for r in runs if r["run_id"] == chosen)
            # The cloud runner logs UTC; locally the agent logs local time.
            clock = datetime.now(timezone.utc).replace(tzinfo=None) if in_cloud else datetime.now()
            age = (clock - datetime.fromisoformat(run["started_at"])).total_seconds()
            if in_cloud and live:
                st.caption("**Replay.** The agent runs on GitHub Actions and its data reaches this app about "
                           "once a minute, so the chart replays the latest run's logged steps one by one.")
            st.caption(f"Showing {'the latest file' if live else 'the file you picked'}: **{run['file_name']}** · "
                       f"started {age:.0f} seconds ago"
                       + (" · turn this off to pick an older run" if live else ""))
            steps = data.steps(conn, chosen)
            shown = replay(chosen, steps) if in_cloud and live else steps
            calls = data.usage(conn, chosen)
            dec = data.decision(conn, chosen)
            imp = data.import_row(conn, chosen) or {}
            experts = lambda tasks: ", ".join(dict.fromkeys(c["expert"] for c in calls
                                                            if c["task"] in tasks and c["outcome"] != "failed"))
            st.graphviz_chart(build_dot(shown, {
                "file_name": run["file_name"], "classify_experts": experts(("classify",)),
                "extract_experts": experts(("extract", "escalate")),
                "z": dec["statistic"] if dec else None, "threshold": dec["threshold"] if dec else 3,
                "import_status": imp.get("status") if "act" in shown else None,
                "decided_by": imp.get("decided_by")}))
            st.caption("Grey waiting · blue running · green done · amber warning or held · red failed. "
                       "Dashed = branch not taken. Edge numbers = rows passed on.")
            for step, title, about in STEPS:
                panel(conn, chosen, step, title, about, steps.get(step), calls, run["file_name"])
        finally:
            conn.close()

    body()
