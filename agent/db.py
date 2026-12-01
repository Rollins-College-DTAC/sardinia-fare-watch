"""SQLite log tables and the one helper every query goes through.

Every SQL statement the agent runs goes through Run.run_sql(), which records it
in sql_log with its ? placeholders and its values kept separately. The helper's
own writes to the log tables are not logged, so the log doesn't log itself.
"""

import json
import os
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_log (
  run_id TEXT, step TEXT, file_name TEXT, file_sha256 TEXT,
  started_at TEXT, finished_at TEXT,
  rows_in INTEGER, rows_out INTEGER, rows_rejected INTEGER,
  status TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS sql_log (
  run_id TEXT, step TEXT, file_name TEXT,
  sql_text TEXT, params_json TEXT,
  rows_affected INTEGER, duration_ms INTEGER, executed_at TEXT
);
CREATE TABLE IF NOT EXISTS model_usage_log (
  call_id TEXT, run_id TEXT, step TEXT, task TEXT, expert TEXT, route_reason TEXT,
  prompt_version TEXT, input_tokens INTEGER, output_tokens INTEGER, latency_ms INTEGER,
  confidence REAL, estimated_cost_usd REAL, pii_redacted INTEGER, outcome TEXT,
  called_at TEXT
);
CREATE TABLE IF NOT EXISTS stats_log (
  run_id TEXT, step TEXT, method TEXT, formula_latex TEXT, inputs_json TEXT,
  result REAL, threshold REAL, interpretation TEXT, computed_at TEXT
);
CREATE TABLE IF NOT EXISTS decision_log (
  run_id TEXT, rule TEXT, statistic REAL, threshold REAL, p_value REAL,
  fired INTEGER, action TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS incident_log (
  incident_id TEXT, run_id TEXT, kind TEXT, detail TEXT, status TEXT,
  decided_by TEXT, opened_at TEXT, closed_at TEXT
);
CREATE TABLE IF NOT EXISTS model_cache (
  cache_key TEXT PRIMARY KEY,  -- sha256 of task, expert, prompt version and record
  expert TEXT, output_json TEXT, confidence REAL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS review_queue (
  run_id TEXT, file_name TEXT, quote_id TEXT, reason TEXT,
  status TEXT,                 -- open, accepted, corrected, rejected
  decided_by TEXT, created_at TEXT, decided_at TEXT
);
-- Clean (silver) layer: typed rows written by the Load step.
CREATE TABLE IF NOT EXISTS quotes (
  run_id TEXT, file_name TEXT, quote_id TEXT, airline TEXT, stops INTEGER,
  depart_date TEXT, return_date TEXT, search_date TEXT, days_to_departure INTEGER,
  price_amount REAL, price_currency TEXT, price_usd REAL,  -- price_usd computed in code
  layover_minutes INTEGER, layover_airport TEXT, checked_bags INTEGER,
  category TEXT, urgency INTEGER, classify_expert TEXT, extract_expert TEXT,
  review_status TEXT,          -- ok or review
  loaded_at TEXT,
  PRIMARY KEY (run_id, quote_id)
);
CREATE TABLE IF NOT EXISTS imports (
  run_id TEXT PRIMARY KEY, file_name TEXT, search_date TEXT, days_to_departure INTEGER,
  n_quotes INTEGER, lowest_fare_usd REAL,
  status TEXT,                 -- pending, published, held, released, rejected
  decided_by TEXT, loaded_at TEXT, decided_at TEXT
);
-- Analytics (gold) layer: only imports that were published or released by a person.
CREATE VIEW IF NOT EXISTS gold_imports AS
  SELECT rowid AS seq, * FROM imports WHERE status IN ('published', 'released');
CREATE VIEW IF NOT EXISTS gold_quotes AS
  SELECT q.* FROM quotes q JOIN gold_imports i ON q.run_id = i.run_id;
"""


def now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def connect(data_dir: Path = DATA_DIR) -> sqlite3.Connection:
    """Open analytics.sqlite in WAL mode (the dashboard can read while the agent writes)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir / "analytics.sqlite")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def shorten(value, limit: int = 80):
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value


class Run:
    """One file's trip through the loop: its run ID, file name and hash travel with every log row."""

    def __init__(self, conn: sqlite3.Connection, run_id: str, file_name: str):
        self.conn = conn
        self.run_id = run_id
        self.file_name = file_name
        self.file_sha256 = None

    def run_sql(self, step: str, sql: str, params: tuple = ()) -> list:
        """Run one statement with ? placeholders and record it in sql_log."""
        start = time.perf_counter()
        cur = self.conn.execute(sql, params)
        rows = cur.fetchall()
        rows_affected = len(rows) if cur.description else cur.rowcount
        duration_ms = round((time.perf_counter() - start) * 1000)
        self.conn.execute(
            "INSERT INTO sql_log VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self.run_id, step, self.file_name, sql,
             json.dumps([shorten(p) for p in params]), rows_affected, duration_ms, now()),
        )
        self.conn.commit()
        return rows

    def start(self, step: str) -> int:
        """Write a 'running' row to run_log and return its rowid, for finish()."""
        cur = self.conn.execute(
            "INSERT INTO run_log (run_id, step, file_name, file_sha256, started_at, status)"
            " VALUES (?, ?, ?, ?, ?, 'running')",
            (self.run_id, step, self.file_name, self.file_sha256, now()),
        )
        self.conn.commit()
        return cur.lastrowid

    def finish(self, row: int, status: str, message: str,
               rows_in: int | None = None, rows_out: int | None = None,
               rows_rejected: int | None = None) -> None:
        self.conn.execute(
            "UPDATE run_log SET finished_at = ?, status = ?, message = ?,"
            " rows_in = ?, rows_out = ?, rows_rejected = ? WHERE rowid = ?",
            (now(), status, message, rows_in, rows_out, rows_rejected, row),
        )
        self.conn.commit()
        print(f"[{self.run_id}] {self.file_name}: {status} - {message}", flush=True)

    def incident(self, kind: str, detail: str) -> None:
        """Open an incident for a person to review; the agent never closes one itself."""
        self.conn.execute(
            "INSERT INTO incident_log (incident_id, run_id, kind, detail, status, opened_at)"
            " VALUES (?, ?, ?, ?, 'open', ?)",
            (f"inc-{uuid.uuid4().hex[:8]}", self.run_id, kind, detail, now()),
        )
        self.conn.commit()
