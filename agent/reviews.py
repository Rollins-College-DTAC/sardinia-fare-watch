"""Release / Reject decisions made in the cloud app.

The app starts review.yml, which records the decision as a small JSON file on the
`reviews` branch (append-only, never force-pushed). The pipeline applies every pending
decision through scripts/release.py, the same path a person uses on the command line.

    uv run python -m agent.reviews record --dir reviews   # reads FILE_NAME, DECISION, REVIEWER
"""

import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FILE_NAME = re.compile(r"sardinia-fare-watch_\d{8}-\d{4}(_resend)?\.(csv|json)")
REVIEWER = re.compile(r"[\w .'-]{1,60}")


def validate(file_name: str, decision: str, reviewer: str) -> dict:
    """Workflow inputs are untrusted text: accept only the exact shapes we expect."""
    if not FILE_NAME.fullmatch(file_name or ""):
        raise ValueError("file_name is not an import file name")
    if decision not in ("release", "reject"):
        raise ValueError("decision must be release or reject")
    if not REVIEWER.fullmatch(reviewer or "") or not reviewer.strip():
        raise ValueError("reviewer must be 1-60 letters, digits, spaces or . ' -")
    return {"file_name": file_name, "decision": decision, "reviewer": reviewer.strip()}


def record(directory: Path) -> Path:
    d = validate(os.environ.get("FILE_NAME", ""), os.environ.get("DECISION", ""), os.environ.get("REVIEWER", ""))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{stamp}_{d['file_name']}.json"
    path.write_text(json.dumps({**d, "requested_at": stamp}) + "\n")
    return path


def pending(repo: Path) -> list[dict]:
    """Every decision file on origin/reviews, oldest first. Empty if the branch doesn't exist yet."""
    fetched = subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin",
                              "+refs/heads/reviews:refs/remotes/origin/reviews"], capture_output=True)
    if fetched.returncode:
        return []
    names = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", "origin/reviews"],
                           capture_output=True, text=True).stdout.split()
    out = []
    for name in sorted(n for n in names if n.endswith(".json")):
        text = subprocess.run(["git", "-C", str(repo), "show", f"origin/reviews:{name}"],
                              capture_output=True, text=True).stdout
        try:
            raw = json.loads(text)
            out.append(validate(raw.get("file_name"), raw.get("decision"), raw.get("reviewer")))
        except (ValueError, AttributeError):
            print(f"skipped malformed review file {name}", flush=True)
    return out


def apply(conn, decisions: list[dict]) -> int:
    """Apply decisions to imports that are still held. Already-decided ones are skipped."""
    from scripts.release import decide_hold

    applied = 0
    for d in decisions:
        held = conn.execute("SELECT 1 FROM imports WHERE file_name = ? AND status = 'held'",
                            (d["file_name"],)).fetchone()
        if held:
            decide_hold(conn, d["file_name"], d["reviewer"], reject=d["decision"] == "reject")
            applied += 1
    return applied


def main() -> None:
    parser = argparse.ArgumentParser(description="Record a review decision (used by review.yml).")
    parser.add_argument("command", choices=["record"])
    parser.add_argument("--dir", type=Path, required=True, help="checked-out reviews branch")
    args = parser.parse_args()
    print(f"recorded {record(args.dir).name}")


if __name__ == "__main__":
    main()
