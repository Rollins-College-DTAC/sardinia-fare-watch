import csv
import json
import random
import re
from datetime import datetime, timedelta

from generator.generate import expected_lowest, run, write_import

NAME = re.compile(r"^sardinia-fare-watch_\d{8}-\d{4}\.(csv|json)$")
T0 = datetime(2026, 12, 1, 14, 5)


def read_log(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def test_names_alternate_csv_then_json(tmp_path):
    log = tmp_path / "generator_log.csv"
    rng = random.Random(1)
    first = write_import(tmp_path / "inbox", log, T0, rng, anomaly=None)
    second = write_import(tmp_path / "inbox", log, T0 + timedelta(minutes=1), rng, anomaly=None)
    assert NAME.match(first.name) and first.suffix == ".csv"
    assert NAME.match(second.name) and second.suffix == ".json"
    assert first.name == "sardinia-fare-watch_20261201-1405.csv"


def test_records_have_free_text_and_5_to_10_quotes(tmp_path):
    rng = random.Random(2)
    path = write_import(tmp_path, tmp_path / "log.csv", T0, rng, index=1, anomaly=None)
    quotes = json.loads(path.read_text())["quotes"]
    assert 5 <= len(quotes) <= 11  # 10 plus an occasional duplicate row
    assert all("remarks" in q for q in quotes)


def test_every_file_is_logged_by_name(tmp_path):
    log = tmp_path / "generator_log.csv"
    clock = iter(T0 + timedelta(minutes=m) for m in range(10))
    run(3, inbox=tmp_path / "inbox", log_path=log, seed=3, sleep=lambda s: None,
        clock=lambda: next(clock))
    imports = [r for r in read_log(log) if r["kind"] == "import"]
    assert [r["import_index"] for r in imports] == ["0", "1", "2"]
    for row in read_log(log):
        assert (tmp_path / "inbox" / row["file_name"]).exists()


def test_seeded_anomaly_is_logged_and_drops_the_fare(tmp_path):
    log = tmp_path / "generator_log.csv"
    write_import(tmp_path, log, T0, random.Random(4), index=5, anomaly="drop")
    row = read_log(log)[0]
    assert row["anomaly"] == "1" and row["anomaly_kind"] == "drop"
    assert float(row["lowest_fare_usd"]) < 0.7 * expected_lowest(5)


def test_about_one_in_ten_imports_is_an_anomaly(tmp_path):
    log = tmp_path / "generator_log.csv"
    rng = random.Random(5)
    for i in range(300):
        write_import(tmp_path / "inbox", log, T0 + timedelta(minutes=i), rng)
    imports = [r for r in read_log(log) if r["kind"] == "import"]
    rate = sum(r["anomaly"] == "1" for r in imports) / len(imports)
    assert 0.05 < rate < 0.15
