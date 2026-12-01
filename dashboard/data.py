"""Read-only access to the agent's data for the dashboard. The dashboard never writes."""

import json
import os
import sqlite3
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))


def resolve_dir() -> Path:
    """The data branch (downloaded) in cloud mode, otherwise the local data folder."""
    from dashboard import cloud
    return cloud.data_dir() if cloud.enabled() else Path(os.environ.get("DATA_DIR", DATA_DIR))


def connect(data_dir: Path | None = None) -> sqlite3.Connection | None:
    path = (data_dir or resolve_dir()) / "analytics.sqlite"
    if not path.exists():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def rows(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def recent_runs(conn, limit: int = 200) -> list[dict]:
    return rows(conn, "SELECT run_id, file_name, MIN(started_at) AS started_at FROM run_log"
                      " WHERE step != 'release' GROUP BY run_id ORDER BY MIN(rowid) DESC LIMIT ?", (limit,))


def steps(conn, run_id: str) -> dict[str, dict]:
    return {r["step"]: r for r in rows(conn, "SELECT * FROM run_log WHERE run_id = ? ORDER BY rowid", (run_id,))}


def sql_for(conn, run_id: str, step: str) -> list[dict]:
    return rows(conn, "SELECT sql_text, params_json, rows_affected, duration_ms FROM sql_log"
                      " WHERE run_id = ? AND step = ? ORDER BY rowid", (run_id, step))


def usage(conn, run_id: str) -> list[dict]:
    return rows(conn, "SELECT task, expert, route_reason, prompt_version, input_tokens, output_tokens,"
                      " latency_ms, confidence, estimated_cost_usd, outcome FROM model_usage_log"
                      " WHERE run_id = ? ORDER BY rowid", (run_id,))


def decision(conn, run_id: str) -> dict | None:
    found = rows(conn, "SELECT * FROM decision_log WHERE run_id = ? AND rule = 'anomaly'", (run_id,))
    return found[0] if found else None


def stats_for(conn, run_id: str, step: str) -> list[dict]:
    found = rows(conn, "SELECT * FROM stats_log WHERE run_id = ? AND step = ? ORDER BY rowid", (run_id, step))
    for r in found:
        r["inputs"] = json.loads(r["inputs_json"])
    return found


def import_row(conn, run_id: str) -> dict | None:
    found = rows(conn, "SELECT * FROM imports WHERE run_id = ?", (run_id,))
    return found[0] if found else None


def incidents(conn, run_id: str) -> list[dict]:
    return rows(conn, "SELECT * FROM incident_log WHERE run_id = ? ORDER BY rowid", (run_id,))


def review_items(conn, run_id: str) -> list[dict]:
    return rows(conn, "SELECT quote_id, reason, status, decided_by FROM review_queue WHERE run_id = ?", (run_id,))


def held(conn) -> list[dict]:
    return rows(conn, "SELECT i.run_id, i.file_name, i.lowest_fare_usd, d.statistic AS z, d.threshold,"
                      " (SELECT detail FROM incident_log n WHERE n.run_id = i.run_id AND n.kind = 'anomaly'"
                      "  ORDER BY n.rowid DESC LIMIT 1) AS detail"
                      " FROM imports i LEFT JOIN decision_log d ON d.run_id = i.run_id AND d.rule = 'anomaly'"
                      " WHERE i.status = 'held' ORDER BY i.rowid")


def enriched(run_id: str, data_dir: Path | None = None) -> list[dict]:
    """This run's enriched records from TinyDB, read as plain JSON (no write handle)."""
    path = (data_dir or resolve_dir()) / "raw.json"
    if not path.exists():
        return []
    table = json.loads(path.read_text() or "{}").get("enriched", {})
    return [d for d in table.values() if d["run_id"] == run_id]
