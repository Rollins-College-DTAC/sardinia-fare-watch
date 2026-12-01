"""Run the agent inside one GitHub Actions job: one import per minute for N minutes.

Same pipeline code as local mode; only the paths and the save step differ. After every
import the state folder (TinyDB, SQLite, generator log, exports) is committed to the
`data` branch as a single amended commit and force-pushed, so the branch never grows.
The history lives in the log tables inside the database.

    uv run python -m agent.cloud_loop --minutes 15 --state state --push
    uv run python -m agent.cloud_loop --minutes 0 --state state --push   # apply reviews only
"""

import argparse
import random
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from agent import etl, reviews
from agent.db import connect
from agent.export import write_summary
from generator.generate import write_import

MAX_MINUTES = 30  # keeps a demo run inside the shared class credits
STATE_FILES = ["analytics.sqlite", "raw.json", "generator_log.csv", "exports"]


def git(state: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(state), *args], check=check, capture_output=True, text=True)


def save(conn, state: Path, push: bool) -> None:
    """Fold the WAL into the database file, then replace the data branch's single commit."""
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    (state / ".gitignore").write_text("*-wal\n*-shm\ninbox/\nprocessed/\nquarantine/\n")
    git(state, "add", ".gitignore", *[f for f in STATE_FILES if (state / f).exists()])
    has_commit = git(state, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
    message = f"Agent state at {datetime.now().isoformat(timespec='seconds')}"
    git(state, "commit", "-q", "--allow-empty", "-m", message, *(["--amend"] if has_commit else []))
    if push:
        git(state, "push", "-q", "--force", "origin", "HEAD:data")


def step(conn, state: Path, dirs: dict, repo: Path, rng: random.Random, new_import: bool, push: bool) -> None:
    applied = reviews.apply(conn, reviews.pending(repo))
    if applied:
        print(f"applied {applied} review decision(s)", flush=True)
    if new_import:
        write_import(dirs["inbox"], state / "generator_log.csv", datetime.now(), rng)
        etl.scan_inbox(conn, dirs["inbox"], state, dirs["processed"], dirs["quarantine"])
    write_summary(conn, state / "exports" / "daily_summary.json")
    save(conn, state, push)


def run(minutes: int, state: Path, repo: Path, push: bool, sleep=time.sleep) -> None:
    minutes = max(0, min(minutes, MAX_MINUTES))
    etl.SETTLE_SECONDS = 0  # we write each file ourselves, fully, before scanning
    work = Path(tempfile.mkdtemp(prefix="fare-watch-"))
    dirs = {name: work / name for name in ("inbox", "processed", "quarantine")}
    rng = random.Random()
    conn = connect(state)
    try:
        if minutes == 0:
            step(conn, state, dirs, repo, rng, new_import=False, push=push)
        for minute in range(minutes):
            started = time.monotonic()
            step(conn, state, dirs, repo, rng, new_import=True, push=push)
            print(f"minute {minute + 1}/{minutes} done in {time.monotonic() - started:.0f}s", flush=True)
            if minute < minutes - 1:
                sleep(max(0.0, 60 - (time.monotonic() - started)))
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent once a minute and save state to the data branch.")
    parser.add_argument("--minutes", type=int, default=15, help=f"imports to make (0 = apply reviews only; max {MAX_MINUTES})")
    parser.add_argument("--state", type=Path, required=True, help="checked-out data branch")
    parser.add_argument("--repo", type=Path, default=Path("."), help="main checkout, to read the reviews branch")
    parser.add_argument("--push", action="store_true", help="force-push state to the data branch")
    args = parser.parse_args()
    run(args.minutes, args.state, args.repo, args.push)


if __name__ == "__main__":
    main()
