import json
import random
import sqlite3
import subprocess
from datetime import datetime

import pytest

from agent import cloud_loop, etl, reviews
from agent.db import connect
from generator.generate import write_import


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True).stdout


def new_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "test")
    return path


def test_cloud_loop_keeps_the_data_branch_one_commit_deep(tmp_path):
    state = new_repo(tmp_path / "state")
    cloud_loop.run(2, state, repo=tmp_path, push=False, sleep=lambda s: None)

    assert git(state, "rev-list", "--count", "HEAD").strip() == "1"  # amended, never stacked
    tracked = set(git(state, "ls-files").split())
    assert {"analytics.sqlite", "raw.json", "generator_log.csv", "exports/daily_summary.json"} <= tracked
    assert not any(f.endswith(("-wal", "-shm")) for f in tracked)
    # The committed database file is complete on its own (WAL folded in before commit).
    copy = tmp_path / "copy.sqlite"
    copy.write_bytes(subprocess.run(["git", "-C", str(state), "show", "HEAD:analytics.sqlite"],
                                    check=True, capture_output=True).stdout)
    assert sqlite3.connect(copy).execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 2
    summary = json.loads((state / "exports" / "daily_summary.json").read_text())
    assert summary["imports"]["total"] == 2 and summary["simulated_data"] is True


def test_minutes_are_capped_for_shared_credits(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cloud_loop, "step", lambda *a, **k: calls.append(k["new_import"]))
    cloud_loop.run(500, new_repo(tmp_path / "s"), repo=tmp_path, push=False, sleep=lambda s: None)
    assert len(calls) == cloud_loop.MAX_MINUTES


@pytest.mark.parametrize("file_name,decision,reviewer", [
    ("x.csv; rm -rf /", "release", "Chris"),
    ("sardinia-fare-watch_20261201-0916.csv\n", "release", "Chris"),
    ("sardinia-fare-watch_20261201-0916.csv", "delete", "Chris"),
    ("sardinia-fare-watch_20261201-0916.csv", "release", "$(whoami)"),
    ("sardinia-fare-watch_20261201-0916.csv", "release", "   "),
])
def test_review_inputs_are_refused_unless_exact(file_name, decision, reviewer):
    with pytest.raises(ValueError):
        reviews.validate(file_name, decision, reviewer)


def test_a_cloud_decision_reaches_the_held_import(tmp_path, monkeypatch):
    # A held import, as the pipeline leaves it.
    monkeypatch.setattr(etl, "SETTLE_SECONDS", 0)
    data, inbox = tmp_path / "data", tmp_path / "inbox"
    conn = connect(data)
    for i in range(15):
        write_import(inbox, data / "generator_log.csv", datetime(2026, 12, 1, 14, i), random.Random(i),
                     index=i, anomaly="drop" if i == 14 else None)
    etl.scan_inbox(conn, inbox, data, tmp_path / "processed", tmp_path / "quarantine")
    held = conn.execute("SELECT file_name FROM imports WHERE status = 'held'").fetchone()[0]

    # review.yml job 1: record the decision on the reviews branch of the "GitHub" remote.
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    rev = new_repo(tmp_path / "reviews")
    monkeypatch.setenv("FILE_NAME", held)
    monkeypatch.setenv("DECISION", "release")
    monkeypatch.setenv("REVIEWER", "Chris")
    reviews.record(rev)
    git(rev, "add", ".")
    git(rev, "commit", "-q", "-m", "Review decision")
    git(rev, "push", "-q", str(remote), "HEAD:reviews")

    # The pipeline reads the reviews branch and applies the decision once.
    main = new_repo(tmp_path / "main")
    git(main, "remote", "add", "origin", str(remote))
    decisions = reviews.pending(main)
    assert decisions == [{"file_name": held, "decision": "release", "reviewer": "Chris"}]
    assert reviews.apply(conn, decisions) == 1
    assert conn.execute("SELECT status, decided_by FROM imports WHERE file_name = ?", (held,)).fetchone() == \
        ("released", "Chris")
    assert reviews.apply(conn, decisions) == 0  # already decided: nothing happens twice
    conn.close()
