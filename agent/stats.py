"""The statistical methods. Each returns the formula, the values plugged in, the result
and one plain sentence, so the dashboard can show exactly how a number was made.
log_stat() writes that dict to stats_log.
"""

import json
import math

import numpy as np
import pandas as pd
from scipy import stats as st
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

from agent.db import Run, now


def r2(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 2)


def log_stat(run: Run, step: str, result: dict) -> dict:
    run.conn.execute(
        "INSERT INTO stats_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run.run_id, step, result["method"], result["formula_latex"], json.dumps(result["inputs"]),
         result["result"], result.get("threshold"), result["interpretation"], now()),
    )
    run.conn.commit()
    return result


def zscore(x: float, history: list[float], threshold: float) -> dict:
    """How unusual is this import's lowest fare compared with recent published imports?"""
    mean, s = float(np.mean(history)), float(np.std(history, ddof=1))
    z = (x - mean) / s if s else 0.0
    direction = "below" if z < 0 else "above"
    return {"method": "z-score", "formula_latex": r"z = \frac{x - \bar{x}}{s}",
            "inputs": {"x": r2(x), r"\bar{x}": r2(mean), "s": r2(s), "n": len(history)},
            "result": r2(z), "threshold": threshold,
            "interpretation": f"This import's lowest fare (${x:,.0f}) is {abs(z):.1f} standard deviations "
                              f"{direction} the average of the last {len(history)} published imports "
                              f"(${mean:,.0f})."}


def mean_ci(values: list[float], label: str) -> dict:
    """Average fare for a group, with the range the true average likely falls in (95%)."""
    n, mean, s = len(values), float(np.mean(values)), float(np.std(values, ddof=1))
    t = float(st.t.ppf(0.975, n - 1))
    half = t * s / math.sqrt(n)
    return {"method": f"mean with 95% CI: {label}",
            "formula_latex": r"\bar{x} \pm t_{0.975,\,n-1}\,\frac{s}{\sqrt{n}}",
            "inputs": {r"\bar{x}": r2(mean), "t": round(t, 3), "s": r2(s), "n": n},
            "result": r2(mean), "threshold": None, "ci": [r2(mean - half), r2(mean + half)],
            "interpretation": f"{label}: average ${mean:,.0f}; 95% confident the true average is "
                              f"between ${mean - half:,.0f} and ${mean + half:,.0f} (n = {n})."}


def welch_t(a: list[float], b: list[float], label_a: str, label_b: str, alpha: float = 0.05) -> dict:
    """H0: the two groups have the same average fare."""
    t, p = st.ttest_ind(a, b, equal_var=False)
    ma, mb = float(np.mean(a)), float(np.mean(b))
    verdict = "differ" if p < alpha else "do not clearly differ"
    return {"method": f"Welch t-test: {label_a} vs {label_b}",
            "formula_latex": r"t = \frac{\bar{x}_1 - \bar{x}_2}{\sqrt{\dfrac{s_1^2}{n_1} + \dfrac{s_2^2}{n_2}}}",
            "inputs": {r"\bar{x}_1": r2(ma), r"\bar{x}_2": r2(mb),
                       "s_1": r2(np.std(a, ddof=1)), "s_2": r2(np.std(b, ddof=1)),
                       "n_1": len(a), "n_2": len(b)},
            "result": r2(t), "threshold": alpha, "p_value": float(p),
            "interpretation": f"{label_a} average ${ma:,.0f} vs {label_b} ${mb:,.0f}: they {verdict} "
                              f"(p = {p:.3g}; H0: same average fare)."}


def regression(x: list[float], y: list[float], x_label: str, y_label: str) -> dict:
    """Straight-line fit of y on x, plus Pearson r."""
    fit = st.linregress(x, y)
    return {"method": f"regression: {y_label} vs {x_label}",
            "formula_latex": r"r = \frac{\sum (x_i - \bar{x})(y_i - \bar{y})}"
                             r"{\sqrt{\sum (x_i - \bar{x})^2 \sum (y_i - \bar{y})^2}}, "
                             r"\qquad \hat{y} = \beta_0 + \beta_1 x",
            "inputs": {r"\beta_0": r2(fit.intercept), r"\beta_1": r2(fit.slope), "n": len(x),
                       "p": float(fit.pvalue)},
            "result": round(float(fit.rvalue), 3), "threshold": None,
            "interpretation": f"Each +1 in {x_label} changes {y_label} by "
                              f"${fit.slope:,.2f} on average (r = {fit.rvalue:.2f}, n = {len(x)})."}


def _ets(series: np.ndarray, period: int):
    return ETSModel(pd.Series(series), error="add", trend="add", seasonal="add",
                    seasonal_periods=period).fit(disp=False)


def forecast(series: list[float], period: int = 7, holdout: float = 0.2) -> tuple[dict, dict]:
    """Next import's lowest fare with a 95% prediction interval, and a backtest against naive."""
    y = np.asarray(series, dtype=float)
    pred = _ets(y, period).get_prediction(start=len(y), end=len(y)).summary_frame(alpha=0.05)
    mean, lo, hi = (float(pred[c].iloc[0]) for c in ("mean", "pi_lower", "pi_upper"))
    sigma = (hi - lo) / (2 * 1.96)
    fc = {"method": "forecast: exponential smoothing (ETS, additive trend and weekly cycle)",
          "formula_latex": r"\hat{y}_{t+h} \pm 1.96\,\hat{\sigma}_h",
          "inputs": {r"\hat{y}_{t+1}": r2(mean), r"\hat{\sigma}_1": r2(sigma), "n": len(y)},
          "result": r2(mean), "threshold": None, "interval": [r2(lo), r2(hi)],
          "interpretation": f"Next import's lowest fare: about ${mean:,.0f}; 95% prediction interval "
                            f"${lo:,.0f} to ${hi:,.0f}."}

    cut = len(y) - max(3, round(len(y) * holdout))
    train, test = y[:cut], y[cut:]
    ets = np.asarray(_ets(train, period).forecast(len(test)))
    naive = np.full(len(test), train[-1])
    mae = {k: float(np.mean(np.abs(test - f))) for k, f in (("ets", ets), ("naive", naive))}
    mape = {k: float(100 * np.mean(np.abs((test - f) / test))) for k, f in (("ets", ets), ("naive", naive))}
    better = "beats" if mae["ets"] < mae["naive"] else "does not beat"
    bt = {"method": "forecast backtest: MAE and MAPE vs naive",
          "formula_latex": r"\mathrm{MAE} = \frac{1}{n}\sum_t \lvert y_t - \hat{y}_t \rvert, \qquad "
                           r"\mathrm{MAPE} = \frac{100}{n}\sum_t \left\lvert \frac{y_t - \hat{y}_t}{y_t} \right\rvert",
          "inputs": {"MAE_ets": r2(mae["ets"]), "MAE_naive": r2(mae["naive"]),
                     "MAPE_ets": r2(mape["ets"]), "MAPE_naive": r2(mape["naive"]),
                     "n_train": len(train), "n_test": len(test)},
          "result": r2(mae["ets"]), "threshold": r2(mae["naive"]),
          "interpretation": f"On the last {len(test)} imports held out, the forecast {better} "
                            f"'same as last time' (MAE ${mae['ets']:,.0f} vs ${mae['naive']:,.0f}; "
                            f"MAPE {mape['ets']:.1f}% vs {mape['naive']:.1f}%)."}
    return fc, bt
