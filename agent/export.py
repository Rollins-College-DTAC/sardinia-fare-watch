"""exports/daily_summary.json: what the Claude Routine reads to write the daily report.

Numbers only, from the log tables. No record text, so nothing in it can instruct the Routine.
"""

import json
from datetime import date, datetime
from pathlib import Path

from agent.db import now


def one(conn, sql: str, params: tuple = ()):
    return conn.execute(sql, params).fetchone()


def forecast_check(conn) -> dict | None:
    """The forecast made before the newest published import, against what actually arrived."""
    last = one(conn, "SELECT rowid, file_name, lowest_fare_usd FROM imports WHERE status IN ('published', 'released')"
                     " AND lowest_fare_usd IS NOT NULL ORDER BY rowid DESC LIMIT 1")
    if not last:
        return None
    prev = one(conn, "SELECT s.result, s.inputs_json FROM stats_log s JOIN imports i ON i.run_id = s.run_id"
                     " WHERE s.method LIKE 'forecast: %' AND i.rowid < ? ORDER BY s.rowid DESC LIMIT 1", (last[0],))
    if not prev:
        return None
    inputs = json.loads(prev[1])
    sigma = inputs[r"\hat{\sigma}_1"]
    lo, hi = prev[0] - 1.96 * sigma, prev[0] + 1.96 * sigma
    return {"file_name": last[1], "predicted": prev[0], "interval": [round(lo, 2), round(hi, 2)],
            "actual": last[2], "inside_interval": lo <= last[2] <= hi}


def summary(conn, day: date | None = None) -> dict:
    day = (day or date.today()).isoformat()
    statuses = dict(conn.execute("SELECT status, COUNT(*) FROM imports WHERE loaded_at >= ? GROUP BY status", (day,)))
    holds = [dict(zip(("file_name", "lowest_fare_usd", "status", "decided_by", "z"), r)) for r in conn.execute(
        "SELECT i.file_name, i.lowest_fare_usd, i.status, i.decided_by, d.statistic FROM imports i"
        " JOIN decision_log d ON d.run_id = i.run_id AND d.rule = 'anomaly' AND d.fired = 1"
        " WHERE i.loaded_at >= ? ORDER BY i.rowid", (day,))]
    incidents = [dict(zip(("kind", "status", "count"), r)) for r in conn.execute(
        "SELECT kind, status, COUNT(*) FROM incident_log WHERE opened_at >= ? GROUP BY kind, status", (day,))]
    usage = [dict(zip(("expert", "task", "calls", "failed", "tokens", "cost_usd"), r)) for r in conn.execute(
        "SELECT expert, task, COUNT(*), SUM(outcome = 'failed'), SUM(input_tokens + output_tokens),"
        " ROUND(SUM(estimated_cost_usd), 4) FROM model_usage_log WHERE called_at >= ? AND step != 'evaluate'"
        " GROUP BY expert, task", (day,))]
    open_reviews = one(conn, "SELECT COUNT(*) FROM review_queue WHERE status = 'open'")[0]
    injections = sum(i["count"] for i in incidents if i["kind"] == "injection")
    budget = one(conn, "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM model_usage_log"
                       " WHERE called_at >= ?", (day,))[0]
    return {
        "generated_at": now(), "date": day, "simulated_data": True,
        "imports": {"total": sum(statuses.values()), **statuses},
        "holds": holds, "incidents": incidents, "open_review_items": open_reviews,
        "model_usage": usage, "tokens_today": budget,
        "forecast_check": forecast_check(conn),
        "policy_flags": {"injection_attempts_quarantined": injections,
                         "held_imports_awaiting_a_person": sum(h["status"] == "held" for h in holds)},
    }


def write_summary(conn, path: Path) -> dict:
    s = summary(conn)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(s, indent=2) + "\n")
    return s
