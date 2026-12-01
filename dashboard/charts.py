"""Altair charts shared by the dashboard pages and scripts/export_charts.py (README PNGs)."""

import altair as alt
import pandas as pd

STATUS_COLORS = alt.Scale(domain=["published", "held", "released", "rejected"],
                          range=["#2563eb", "#f59e0b", "#16a34a", "#9ca3af"])


def lowest_fare(imports: list[dict]) -> alt.Chart:
    """Lowest fare per import, every import shown, colored by what happened to it."""
    df = pd.DataFrame(imports)
    base = alt.Chart(df).encode(x=alt.X("seq:Q", title="Import #"))
    line = base.transform_filter(alt.FieldOneOfPredicate("status", ["published", "released"])) \
        .mark_line(color="#93c5fd", strokeJoin="round").encode(y=alt.Y("lowest_fare_usd:Q", title="Lowest fare (USD)",
                                                   scale=alt.Scale(zero=False)))
    points = base.mark_circle(size=60).encode(
        y="lowest_fare_usd:Q", color=alt.Color("status:N", scale=STATUS_COLORS, title="Import"),
        tooltip=["file_name", alt.Tooltip("lowest_fare_usd:Q", format="$,.2f"), "status"])
    return (line + points).properties(title="Lowest round-trip fare per import", height=280)


def forecast(series: list[float], stat: dict) -> alt.Chart:
    """Published lowest fares plus the next-import forecast and its 95% prediction interval."""
    hist = pd.DataFrame({"import": range(1, len(series) + 1), "fare": series})
    lo, hi = stat["interval"]
    nxt = pd.DataFrame({"import": [len(series) + 1], "fare": [stat["result"]], "lo": [lo], "hi": [hi]})
    line = alt.Chart(hist).mark_line(point=True, strokeJoin="round").encode(
        x=alt.X("import:Q", title="Published import #"),
        y=alt.Y("fare:Q", title="Lowest fare (USD)", scale=alt.Scale(zero=False)))
    band = alt.Chart(nxt).mark_errorbar(color="#dc2626", thickness=2, ticks=True).encode(
        x="import:Q", y=alt.Y("lo:Q", title="Lowest fare (USD)"), y2="hi:Q")
    point = alt.Chart(nxt).mark_point(color="#dc2626", size=90, filled=True).encode(
        x="import:Q", y="fare:Q", tooltip=[alt.Tooltip("fare:Q", format="$,.0f", title="forecast"),
                                           alt.Tooltip("lo:Q", format="$,.0f"), alt.Tooltip("hi:Q", format="$,.0f")])
    return (line + band + point).properties(title="Forecast of the next lowest fare (95% prediction interval)",
                                            height=280)


def mean_ci(stats: list[dict]) -> alt.Chart:
    """Average fare by group with 95% confidence intervals."""
    df = pd.DataFrame([{"group": s["method"].split(": ", 1)[1], "mean": s["result"],
                        "lo": s["ci"][0], "hi": s["ci"][1], "n": s["inputs"]["n"]} for s in stats])
    base = alt.Chart(df).encode(y=alt.Y("group:N", title=None, sort="-x"))
    bars = base.mark_errorbar(ticks=True).encode(x=alt.X("lo:Q", title="Average fare (USD), 95% CI",
                                                         scale=alt.Scale(zero=False)), x2="hi:Q")
    dots = base.mark_point(filled=True, size=70).encode(
        x="mean:Q", tooltip=["group", alt.Tooltip("mean:Q", format="$,.0f"), "n"])
    return (bars + dots).properties(title="Average fare by group", height=40 + 28 * len(df))


def regression(pairs: list[tuple], stat: dict) -> alt.Chart:
    df = pd.DataFrame(pairs, columns=["days", "fare"])
    b0, b1 = stat["inputs"][r"\beta_0"], stat["inputs"][r"\beta_1"]
    fit = pd.DataFrame({"days": [df.days.min(), df.days.max()]})
    fit["fare"] = b0 + b1 * fit.days
    dots = alt.Chart(df).mark_circle(size=45, opacity=0.7).encode(
        x=alt.X("days:Q", title="Days to departure", scale=alt.Scale(reverse=True)),
        y=alt.Y("fare:Q", title="Lowest fare (USD)", scale=alt.Scale(zero=False)))
    line = alt.Chart(fit).mark_line(color="#dc2626").encode(x="days:Q", y="fare:Q")
    return (dots + line).properties(title=f"Lowest fare vs days to departure (r = {stat['result']})", height=280)


def swimlane(calls: list[dict]) -> alt.Chart:
    df = pd.DataFrame(calls)
    return alt.Chart(df).mark_tick(thickness=3, size=18).encode(
        x=alt.X("called_at:T", title="Time"), y=alt.Y("expert:N", title=None),
        color=alt.Color("task:N", title="Task"),
        tooltip=["called_at", "task", "expert", "route_reason", "confidence", "outcome"],
    ).properties(title="Which expert handled what, and when", height=60 + 40 * df.expert.nunique())


def task_expert(calls: list[dict]) -> alt.Chart:
    df = pd.DataFrame(calls)
    return alt.Chart(df).mark_bar().encode(
        y=alt.Y("task:N", title=None), x=alt.X("count():Q", title="Calls"),
        color=alt.Color("expert:N", title="Expert"), tooltip=["task", "expert", "outcome", "count()"],
    ).properties(title="Task → expert", height=60 + 30 * df.task.nunique())


def step_durations(rows: list[dict]) -> alt.Chart:
    df = pd.DataFrame(rows)
    return alt.Chart(df).mark_bar().encode(
        x=alt.X("file_name:N", title="File", sort=None, axis=alt.Axis(labels=False, ticks=False)),
        y=alt.Y("seconds:Q", title="Seconds"), color=alt.Color("step:N", title="Step", sort=None),
        tooltip=["file_name", "step", alt.Tooltip("seconds:Q", format=".2f"), "status"],
    ).properties(title="Step durations, last 30 runs", height=280)


def calibration(bins: list[dict]) -> alt.Chart:
    """When an expert says it is X% sure, how often is it right?"""
    df = pd.DataFrame(bins)
    diag = alt.Chart(pd.DataFrame({"x": [0, 1]})).mark_line(strokeDash=[4, 4], color="#9ca3af").encode(
        x="x:Q", y="x:Q")
    pts = alt.Chart(df).mark_line(point=True).encode(
        x=alt.X("confidence:Q", title="Mean stated confidence", scale=alt.Scale(domain=[0, 1])),
        y=alt.Y("accuracy:Q", title="Share actually right", scale=alt.Scale(domain=[0, 1])),
        color=alt.Color("expert:N", title="Expert"), tooltip=["expert", "confidence", "accuracy", "n"])
    return (diag + pts).properties(title="Calibration on the gold set (dashed = perfect)", height=280, width=320)
