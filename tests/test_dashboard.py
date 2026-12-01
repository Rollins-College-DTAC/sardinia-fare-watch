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
    yield out
    mp.undo()


@pytest.fixture
def in_big(big, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # per test, so the app's load_dotenv() never reads the real .env
    return big


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_on_real_data(in_big, page):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page(f"dashboard/pages/{page}.py").run()
    assert not at.exception, at.exception


def test_analytics_shows_each_method_with_its_formula(in_big):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("dashboard/pages/analytics_page.py").run()
    latex = " ".join(l.value for l in at.latex)
    for formula in (r"t_{0.975", r"\sqrt{\dfrac{s_1^2}", r"\hat{y} = \beta_0", r"\hat{y}_{t+h} \pm 1.96"):
        assert formula in latex, formula
    assert [m.label for m in at.metric][:2] == ["Imports decided", "Held"]
    assert any(m.label == "Recall" for m in at.metric)


def test_chart_pngs_export(in_big, tmp_path):
    from scripts import export_charts
    conn = connect_ro()
    names = set(export_charts.build(conn))
    assert {"lowest_fare_per_import", "average_fare_ci", "fare_vs_days_regression", "forecast"} <= names
    chart = export_charts.build(conn)["forecast"]
    chart.save(tmp_path / "f.png")
    assert (tmp_path / "f.png").stat().st_size > 1000
    conn.close()


# Cloud mode (Streamlit Community Cloud): data from the data branch, decisions through review.yml

@pytest.fixture
def cloud_mode(seeded, tmp_path, monkeypatch):
    """The seeded data served as if from the data branch; no network."""
    from dashboard import cloud
    data_dir, run_id, file_name = seeded
    monkeypatch.setenv("GH_DATA_TOKEN", "test")
    monkeypatch.setattr(cloud.tempfile, "gettempdir", lambda: str(tmp_path / "download"))
    (tmp_path / "download").mkdir()
    monkeypatch.setattr(cloud, "_download", lambda name: (data_dir / name).read_bytes())
    sent = []
    monkeypatch.setattr(cloud, "dispatch_review", lambda *a: sent.append(a) or (True, "Decision sent"))
    return data_dir, run_id, file_name, sent


def test_cloud_app_reads_the_data_branch_and_says_it_is_a_replay(cloud_mode):
    data_dir, run_id, file_name, _ = cloud_mode
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("Replay." in c.value for c in at.caption)
    assert "1 import held" in at.error[0].value


def test_cloud_decisions_need_a_passcode_and_go_to_review_yml(cloud_mode, monkeypatch):
    data_dir, run_id, file_name, sent = cloud_mode
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.button(key=f"rel-{run_id}").disabled  # no passcode set: locked in the cloud

    monkeypatch.setenv("REVIEWER_PASSCODE", "right-one")
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.text_input(key=f"name-{run_id}").input("Chris")
    at.text_input(key=f"code-{run_id}").input("right-one")
    at.button(key=f"rel-{run_id}").click().run()
    assert sent == [(file_name, "release", "Chris")]
    assert import_status(data_dir, file_name) == "held"  # the app never writes; review.yml applies it
    assert any("Decision sent" in m.value for m in at.success)
    at.run()  # next refresh: the held import shows the decision as pending, without buttons
    assert any("waiting for review.yml" in i.value for i in at.info)


def test_requirements_txt_matches_the_pinned_dependencies():
    import tomllib
    root = Path(APP).parent
    pins = tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]
    lines = set((root / "requirements.txt").read_text().split())
    assert all(p in lines for p in pins), "re-export: uv export --format requirements-txt --no-dev --no-hashes --no-emit-project -o requirements.txt"
