import json
import random
import shutil
from datetime import datetime

import pytest
from tinydb import TinyDB

from agent import etl
from agent.db import connect
from generator.generate import write_import


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(etl, "SETTLE_SECONDS", 0)
    dirs = {name: tmp_path / name for name in ("inbox", "data", "processed", "quarantine")}
    conn = connect(dirs["data"])
    yield conn, dirs
    conn.close()


def scan(conn, dirs):
    return etl.scan_inbox(conn, dirs["inbox"], dirs["data"], dirs["processed"], dirs["quarantine"])


def make_file(dirs, index=0, minute=5):
    return write_import(dirs["inbox"], dirs["data"] / "generator_log.csv",
                        datetime(2026, 12, 1, 14, minute), random.Random(index),
                        index=index, anomaly=None)


def test_new_file_is_landed_raw_in_tinydb_and_moved(env):
    conn, dirs = env
    path = make_file(dirs)
    n_rows = len(path.read_text().splitlines()) - 1
    assert scan(conn, dirs) == {"landed": 1, "skipped": 0, "quarantined": 0}
    assert (dirs["processed"] / path.name).exists()
    with TinyDB(dirs["data"] / "raw.json") as raw:
        docs = raw.all()
    assert len(docs) == n_rows
    assert docs[0]["file_name"] == path.name and "price" in docs[0]["record"]


def test_renamed_duplicate_is_skipped_and_logged(env):
    conn, dirs = env
    path = make_file(dirs)
    copy = dirs["inbox"] / f"{path.stem}_resend{path.suffix}"
    shutil.copyfile(path, copy)
    assert scan(conn, dirs) == {"landed": 1, "skipped": 1, "quarantined": 0}
    status, message = conn.execute(
        "SELECT status, message FROM run_log WHERE step = 'detect' AND file_name = ?",
        (copy.name,)).fetchone()
    assert status == "warning"
    assert message.startswith(f"duplicate: same SHA-256 as {path.name}")
    with TinyDB(dirs["data"] / "raw.json") as raw:
        assert {d["file_name"] for d in raw.all()} == {path.name}


def test_unreadable_file_is_quarantined_with_an_incident(env):
    conn, dirs = env
    dirs["inbox"].mkdir()
    bad = dirs["inbox"] / "sardinia-fare-watch_20261201-1405.json"
    bad.write_text("{not json")
    assert scan(conn, dirs)["quarantined"] == 1
    assert (dirs["quarantine"] / bad.name).exists()
    assert conn.execute("SELECT kind, status FROM incident_log").fetchone() == ("failure", "open")


def test_sql_log_keeps_placeholders_and_values_apart(env):
    conn, dirs = env
    make_file(dirs)
    scan(conn, dirs)
    sql_text, params_json = conn.execute("SELECT sql_text, params_json FROM sql_log").fetchone()
    assert "file_sha256 = ?" in sql_text
    assert len(json.loads(params_json)[0]) == 64  # the SHA-256 value, logged separately


def test_every_step_finishes_in_run_log(env):
    conn, dirs = env
    make_file(dirs, index=0, minute=5)
    make_file(dirs, index=1, minute=6)
    scan(conn, dirs)
    rows = conn.execute("SELECT step, status, finished_at FROM run_log").fetchall()
    steps = ["detect", "land", "redact", "classify", "extract", "validate",
             "load", "decide", "act", "analyze"]
    assert [r[0] for r in rows] == steps * 2
    assert all(status != "running" and finished for _, status, finished in rows)
