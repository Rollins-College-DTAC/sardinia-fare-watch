"""Start the agent.

    uv run python -m agent.run           # scan inbox/ every 15 seconds until stopped
    uv run python -m agent.run --once    # one pass, then exit (used by GitHub Actions)
"""

import argparse
from datetime import datetime

from apscheduler.schedulers.blocking import BlockingScheduler

from agent.config import load_dotenv
from agent.db import connect
from agent.etl import scan_inbox

SCAN_SECONDS = 15


def run_once() -> None:
    conn = connect()
    try:
        counts = scan_inbox(conn)
    finally:
        conn.close()
    if any(counts.values()):
        print(f"pass done: {counts}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sardinia Fare Watch agent")
    parser.add_argument("--once", action="store_true", help="one pass over inbox/, then exit")
    args = parser.parse_args()
    load_dotenv()
    if args.once:
        run_once()
        return
    scheduler = BlockingScheduler()
    scheduler.add_job(run_once, "interval", seconds=SCAN_SECONDS,
                      next_run_time=datetime.now(), max_instances=1)
    print(f"agent scanning inbox/ every {SCAN_SECONDS}s (Ctrl+C to stop)", flush=True)
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass


if __name__ == "__main__":
    main()
