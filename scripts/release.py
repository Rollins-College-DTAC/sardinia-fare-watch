"""A person releases or rejects an import the agent held.

Usage:
    uv run python -m scripts.release <file_name> --by "Your Name"            # publish to gold
    uv run python -m scripts.release <file_name> --by "Your Name" --reject   # keep out of gold

Nothing is deleted: a rejected import stays in SQLite with status 'rejected'.
"""

import argparse

from agent.db import Run, connect, now


def decide_hold(conn, file_name: str, by: str, reject: bool = False) -> str:
    rows = conn.execute("SELECT run_id FROM imports WHERE file_name = ? AND status = 'held'",
                        (file_name,)).fetchall()
    if not rows:
        raise SystemExit(f"no held import named {file_name}")
    run = Run(conn, rows[0][0], file_name)
    status = "rejected" if reject else "released"
    when = now()
    row = run.start("release")
    run.run_sql("release", "UPDATE imports SET status = ?, decided_by = ?, decided_at = ? WHERE run_id = ?",
                (status, by, when, run.run_id))
    run.run_sql("release", "UPDATE incident_log SET status = ?, decided_by = ?, closed_at = ?"
                           " WHERE run_id = ? AND kind = 'anomaly' AND status = 'open'",
                (status, by, when, run.run_id))
    run.run_sql("release", "UPDATE review_queue SET status = ?, decided_by = ?, decided_at = ?"
                           " WHERE run_id = ? AND quote_id IS NULL AND status = 'open'",
                ("rejected" if reject else "accepted", by, when, run.run_id))
    conn.execute("INSERT INTO decision_log VALUES (?, 'human_review', NULL, NULL, NULL, 0, ?, ?)",
                 (run.run_id, "reject" if reject else "release", when))
    conn.commit()
    run.finish(row, "ok", f"{status} by {by}" + ("" if reject else "; now in gold views"))
    return status


def main() -> None:
    parser = argparse.ArgumentParser(description="Release or reject a held import.")
    parser.add_argument("file_name")
    parser.add_argument("--by", required=True, help="the person deciding")
    parser.add_argument("--reject", action="store_true", help="keep it out of the gold views")
    args = parser.parse_args()
    conn = connect()
    try:
        decide_hold(conn, args.file_name, args.by, args.reject)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
