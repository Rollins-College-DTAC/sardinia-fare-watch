"""ETL step 10, Analyze: recompute the statistics on the gold views after each import.

Every result goes to stats_log with its formula and values. A method is skipped
(and the skip noted in run_log) until there is enough published data for it.
"""

import warnings
from collections import defaultdict

from agent import stats
from agent.db import Run


def analyze(run: Run, cfg: dict) -> int:
    row = run.start("analyze")
    logged, skipped = 0, []

    def log(result):
        nonlocal logged
        stats.log_stat(run, "analyze", result)
        logged += 1

    by_stops, by_airline = defaultdict(list), defaultdict(list)
    for stops, airline, price in run.run_sql(
            "analyze", "SELECT stops, airline, price_usd FROM gold_quotes WHERE price_usd IS NOT NULL"):
        if stops is not None:
            by_stops[stops].append(price)
        if airline is not None:
            by_airline[airline].append(price)
    for label, groups in (("stop", by_stops), ("airline", by_airline)):
        for key, values in sorted(groups.items()):
            if len(values) >= 2:
                log(stats.mean_ci(values, f"{key}-stop fares" if label == "stop" else f"{key} fares"))
    if len(by_stops[1]) >= 2 and len(by_stops[2]) >= 2:
        log(stats.welch_t(by_stops[1], by_stops[2], "1-stop", "2-stop"))
    else:
        skipped.append("t-test")

    imports = run.run_sql("analyze", "SELECT days_to_departure, lowest_fare_usd FROM gold_imports"
                                     " WHERE lowest_fare_usd IS NOT NULL ORDER BY seq")
    pairs = [(d, y) for d, y in imports if d is not None]
    if len(pairs) >= 3 and len({d for d, _ in pairs}) > 1:
        log(stats.regression([d for d, _ in pairs], [y for _, y in pairs],
                             "days to departure", "the lowest fare"))
    else:
        skipped.append("regression")
    f = cfg["forecast"]
    if len(imports) >= f["min_imports"]:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # statsmodels convergence chatter
            for result in stats.forecast([y for _, y in imports], f["season"], f["holdout"]):
                log(result)
    else:
        skipped.append(f"forecast (needs {f['min_imports']} published imports, has {len(imports)})")

    run.finish(row, "ok", f"{logged} statistics logged" + (f"; skipped: {', '.join(skipped)}" if skipped else ""),
               rows_in=len(imports), rows_out=logged)
    return logged
