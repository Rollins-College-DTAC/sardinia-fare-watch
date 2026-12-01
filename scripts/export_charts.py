"""Save the dashboard's charts as PNGs in docs/images/ for the README.

Uses the same chart code as the dashboard (dashboard/charts.py), so the README matches it.

Usage:
    uv run python -m scripts.export_charts
"""

import argparse
from pathlib import Path

from dashboard import charts, data, ui
from dashboard.analytics_page import IMPORTS_SQL
from dashboard.governance_page import calibration_bins

OUT = Path("docs/images")


def build(conn) -> dict:
    """name -> chart, for every chart there is enough data for."""
    out = {}
    imports = data.rows(conn, IMPORTS_SQL)
    if imports:
        out["lowest_fare_per_import"] = charts.lowest_fare(imports)
    _, stats = ui.latest_stats(conn)
    stats = {k: ui.with_extras(v) for k, v in stats.items()}
    cis = [s for m, s in stats.items() if m.startswith("mean with 95% CI")]
    if cis:
        out["average_fare_ci"] = charts.mean_ci(cis)
    reg = next((s for m, s in stats.items() if m.startswith("regression")), None)
    if reg:
        pairs = [(r["days_to_departure"], r["lowest_fare_usd"]) for r in data.rows(
            conn, "SELECT days_to_departure, lowest_fare_usd FROM gold_imports"
                  " WHERE days_to_departure IS NOT NULL AND lowest_fare_usd IS NOT NULL")]
        out["fare_vs_days_regression"] = charts.regression(pairs, reg)
    fc = next((s for m, s in stats.items() if m.startswith("forecast: ")), None)
    if fc:
        series = [r["lowest_fare_usd"] for r in data.rows(
            conn, "SELECT lowest_fare_usd FROM gold_imports WHERE lowest_fare_usd IS NOT NULL ORDER BY seq")]
        out["forecast"] = charts.forecast(series, fc)
    calls = data.rows(conn, "SELECT * FROM model_usage_log WHERE step != 'evaluate'")
    if calls:
        out["moe_task_expert"] = charts.task_expert(calls)
    bins = calibration_bins("v2")
    if bins:
        out["gold_set_calibration"] = charts.calibration(bins)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Export dashboard charts as PNGs.")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    conn = data.connect()
    if conn is None:
        raise SystemExit("no data yet: run the agent first (or set DATA_DIR)")
    args.out.mkdir(parents=True, exist_ok=True)
    for name, chart in build(conn).items():
        path = args.out / f"{name}.png"
        chart.properties(width=640).save(path, scale_factor=2)
        print(f"wrote {path}")
    conn.close()


if __name__ == "__main__":
    main()
