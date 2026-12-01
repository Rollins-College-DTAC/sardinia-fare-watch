"""The ETL loop for one file: Detect, Land, then the model steps in agent/enrich.py.

Detect: log the file's name, size and SHA-256 hash; skip a hash already landed.
Land:   store every record as-is in TinyDB (the raw layer), then move the file
        to processed/ (or quarantine/ if it can't be read) and log where it went.
"""

import csv
import hashlib
import io
import json
import os
import shutil
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from tinydb import TinyDB

from agent.analyze import analyze
from agent.config import load_config
from agent.db import DATA_DIR, Run, now
from agent.decide import act, decide
from agent.enrich import enrich_file
from agent.load import load_file

INBOX = Path(os.environ.get("INBOX_DIR", "inbox"))
PROCESSED = Path(os.environ.get("PROCESSED_DIR", "processed"))
QUARANTINE = Path(os.environ.get("QUARANTINE_DIR", "quarantine"))
SETTLE_SECONDS = 2  # leave files younger than this alone; they may still be being written


def new_run_id() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def parse_records(path: Path, data: bytes) -> list[dict]:
    """Read records from a CSV file or a JSON export. Raises ValueError if unreadable."""
    try:
        text = data.decode("utf-8")
        if path.suffix == ".csv":
            return list(csv.DictReader(io.StringIO(text)))
        if path.suffix == ".json":
            export = json.loads(text)
            records = export["quotes"] if isinstance(export, dict) else export
            if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                raise ValueError("expected a list of records")
            return records
    except (UnicodeDecodeError, json.JSONDecodeError, csv.Error, KeyError) as e:
        raise ValueError(f"{type(e).__name__}: {e}") from e
    raise ValueError(f"unsupported file type {path.suffix!r}")


def move(path: Path, folder: Path, run_id: str) -> Path:
    """Move a file without overwriting anything already there."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / path.name
    if dest.exists():
        dest = folder / f"{path.stem}.{run_id}{path.suffix}"
    shutil.move(path, dest)
    return dest


def process_file(path: Path, conn: sqlite3.Connection, raw: TinyDB, cfg: dict,
                 processed: Path = PROCESSED, quarantine: Path = QUARANTINE) -> str:
    """Detect and land one file. Returns 'landed', 'skipped' or 'quarantined'."""
    run = Run(conn, new_run_id(), path.name)
    data = path.read_bytes()
    run.file_sha256 = hashlib.sha256(data).hexdigest()

    # Detect
    row = run.start("detect")
    seen = run.run_sql(
        "detect",
        "SELECT file_name FROM run_log WHERE step = 'land' AND status = 'ok' AND file_sha256 = ?",
        (run.file_sha256,),
    )
    if seen:
        dest = move(path, processed, run.run_id)
        run.finish(row, "warning",
                   f"duplicate: same SHA-256 as {seen[0][0]}; skipped, moved to {dest.parent.name}/")
        return "skipped"
    run.finish(row, "ok", f"{len(data)} bytes, sha256 {run.file_sha256[:12]}…")

    # Land
    row = run.start("land")
    try:
        records = parse_records(path, data)
    except ValueError as e:
        dest = move(path, quarantine, run.run_id)
        run.finish(row, "failed", f"unreadable ({e}); moved to {dest.parent.name}/", rows_rejected=1)
        run.incident("failure", f"{path.name} could not be read: {e}")
        return "quarantined"

    landed_at = now()
    raw.insert_multiple(
        {"run_id": run.run_id, "file_name": path.name, "file_sha256": run.file_sha256,
         "landed_at": landed_at, "record": record}
        for record in records
    )
    dest = move(path, processed, run.run_id)
    run.finish(row, "ok", f"{len(records)} raw records to TinyDB; moved to {dest.parent.name}/",
               rows_in=len(records), rows_out=len(records), rows_rejected=0)
    enrich_file(run, records, raw, cfg)
    act(run, cfg, decide(run, cfg, load_file(run, raw, cfg)))
    analyze(run, cfg)
    return "landed"


def scan_inbox(conn: sqlite3.Connection, inbox: Path = INBOX, data_dir: Path = DATA_DIR,
               processed: Path = PROCESSED, quarantine: Path = QUARANTINE) -> dict[str, int]:
    """One pass over the inbox, oldest file name first."""
    counts = {"landed": 0, "skipped": 0, "quarantined": 0}
    if not inbox.exists():
        return counts
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    with TinyDB(data_dir / "raw.json") as raw:
        for path in sorted(p for p in inbox.iterdir() if p.is_file()):
            if time.time() - path.stat().st_mtime < SETTLE_SECONDS:
                continue
            counts[process_file(path, conn, raw, cfg, processed, quarantine)] += 1
    return counts
