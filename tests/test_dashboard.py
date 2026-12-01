import random
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from agent import etl
from agent.db import connect
from dashboard.data import connect as connect_ro
from dashboard.flow import build_dot
from generator.generate import write_import

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def seed(tmp_path, monkeypatch, n=15):
    """n − 1 normal imports and one seeded price drop, processed by the agent (rules only)."""
    monkeypatch.setattr(etl, "SETTLE_SECONDS", 0)
    dirs = {n: tmp_path / n for n in ("inbox", "data", "processed", "quarantine")}
    conn = connect(dirs["data"])
    for i in range(n):
        write_import(dirs["inbox"], dirs["data"] / "generator_log.csv",
                     datetime(2026, 12, 1, 14 + i // 60, i % 60), random.Random(i), index=i,
                     anomaly="drop" if i == 14 else None)
    etl.scan_inbox(conn, dirs["inbox"], dirs["data"], dirs["processed"], dirs["quarantine"])
    run_id, file_name = conn.execute("SELECT run_id, file_name FROM imports WHERE status = 'held'").fetchone()
    conn.close()
    monkeypatch.setenv("DATA_DIR", str(dirs["data"]))
    monkeypatch.setenv("GENERATOR_LOG", str(dirs["data"] / "generator_log.csv"))
    return dirs["data"], run_id, file_name


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    data_dir, run_id, file_name = seed(tmp_path, monkeypatch)
    monkeypatch.delenv("REVIEWER_PASSCODE", raising=False)
    monkeypatch.chdir(tmp_path)  # so the app's load_dotenv() never reads the real .env
    return data_dir, run_id, file_name


def import_status(data_dir, file_name):
    with sqlite3.connect(data_dir / "analytics.sqlite") as conn:
        return conn.execute("SELECT status FROM imports WHERE file_name = ?", (file_name,)).fetchone()[0]


def test_held_import_shows_with_its_formula_and_is_released_on_screen(seeded):
    data_dir, run_id, file_name = seeded
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "1 import held" in at.error[0].value
    assert any(file_name in e.label and "z = -" in e.label for e in at.expander)
    assert any(r"\frac{x - \bar{x}}{s}" in l.value for l in at.latex)
    assert any("SELECT lowest_fare_usd FROM gold_imports" in c.value for c in at.code)

    at.text_input(key=f"name-{run_id}").input("Chris")
    at.button(key=f"rel-{run_id}").click().run()
    assert not at.exception
    assert import_status(data_dir, file_name) == "released"
    assert not [e for e in at.error if "held" in e.value]


def test_wrong_passcode_does_not_release(seeded, monkeypatch):
    data_dir, run_id, file_name = seeded
    monkeypatch.setenv("REVIEWER_PASSCODE", "right-one")
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.text_input(key=f"name-{run_id}").input("Chris")
    at.text_input(key=f"code-{run_id}").input("wrong")
    at.button(key=f"rej-{run_id}").click().run()
    assert any("Wrong reviewer passcode" in w.value for w in at.warning)
    assert import_status(data_dir, file_name) == "held"


def test_app_says_how_to_start_when_there_is_no_data(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception and "No data yet" in at.info[0].value


def test_flow_chart_lights_the_branch_taken():
    held = build_dot({"decide": {"status": "warning"}, "act": {"status": "warning"}},
                     {"file_name": "f.csv", "z": -4.2, "threshold": 3.0, "import_status": "held"})
    assert 'decide -> hold [style="solid"]' in held and 'decide -> publish [style="dashed"]' in held
    assert "|z| = 4.20 vs 3" in held
    published = build_dot({"decide": {"status": "ok"}}, {"z": 0.4, "threshold": 3.0, "import_status": "published"})
    assert 'decide -> publish [style="solid"]' in published
    released = build_dot({}, {"import_status": "released", "decided_by": "Chris"})
    assert "released by Chris" in released


PAGES = ["data_page", "models_page", "history_page", "analytics_page", "governance_page"]


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    """30 imports, enough for every statistic including the forecast."""
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("big")
    out = seed(tmp, mp, n=30)
    mp.delenv("REVIEWER_PASSCODE", raising=False)
    mp.chdir(tmp)
    yield out
    mp.undo()


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_on_real_data(big, page):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page(f"dashboard/pages/{page}.py").run()
    assert not at.exception, at.exception


def test_analytics_shows_each_method_with_its_formula(big):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("dashboard/pages/analytics_page.py").run()
    latex = " ".join(l.value for l in at.latex)
    for formula in (r"t_{0.975", r"\sqrt{\dfrac{s_1^2}", r"\hat{y} = \beta_0", r"\hat{y}_{t+h} \pm 1.96"):
        assert formula in latex, formula
    assert [m.label for m in at.metric][:2] == ["Imports decided", "Held"]
    assert any(m.label == "Recall" for m in at.metric)


def test_chart_pngs_export(big, tmp_path):
    from scripts import export_charts
    conn = connect_ro()
    names = set(export_charts.build(conn))
    assert {"lowest_fare_per_import", "average_fare_ci", "fare_vs_days_regression", "forecast"} <= names
    chart = export_charts.build(conn)["forecast"]
    chart.save(tmp_path / "f.png")
    assert (tmp_path / "f.png").stat().st_size > 1000
    conn.close()
