"""ETL steps 8 and 9, Decide and Act.

Decide: z-score of this import's lowest fare against recent published imports.
Act: publish to the gold views, or hold it, open an incident, ask Sonnet (via the
router) to explain it, and put it in the review queue. Only a person releases it
(scripts/release.py); the agent never deletes or overrides data.
"""

from scipy.stats import norm

from agent import experts, stats
from agent.db import Run, now
from agent.enrich import Budget, log_usage, route_with_budget
from agent.experts import ExpertError, Reply
from agent.router import Route
from agent.schemas import Explanation


def log_decision(run: Run, statistic, threshold, p_value, fired: bool, action: str) -> None:
    run.conn.execute("INSERT INTO decision_log VALUES (?, 'anomaly', ?, ?, ?, ?, ?, ?)",
                     (run.run_id, statistic, threshold, p_value, int(fired), action, now()))
    run.conn.commit()


def decide(run: Run, cfg: dict, lowest: float | None) -> dict:
    """Returns {"fired": bool, "z": stats dict or None}."""
    t = cfg["trigger"]
    row = run.start("decide")
    history = [x for (x,) in run.run_sql(
        "decide",
        "SELECT lowest_fare_usd FROM gold_imports WHERE run_id != ? AND lowest_fare_usd IS NOT NULL"
        " ORDER BY seq DESC LIMIT ?",
        (run.run_id, t["window"]))]
    if lowest is None or len(history) < t["min_history"]:
        reason = ("no lowest fare in this import" if lowest is None else
                  f"only {len(history)} published imports to compare with (need {t['min_history']})")
        log_decision(run, None, t["z_threshold"], None, False, "publish")
        run.finish(row, "ok", f"not tested: {reason}; publish", rows_in=len(history))
        return {"fired": False, "z": None}
    z = stats.log_stat(run, "decide", stats.zscore(lowest, history, t["z_threshold"]))
    fired = abs(z["result"]) > t["z_threshold"]
    action = "hold_and_alert" if fired else "publish"
    log_decision(run, z["result"], t["z_threshold"], float(2 * norm.sf(abs(z["result"]))), fired, action)
    run.finish(row, "warning" if fired else "ok",
               f"|z| = {abs(z['result']):.2f} {'>' if fired else '≤'} {t['z_threshold']}: {action}",
               rows_in=len(history))
    return {"fired": fired, "z": z}


def explain(run: Run, cfg: dict, z: dict) -> tuple[str, str]:
    """One-sentence explanation for the reviewer, from Sonnet or a template."""
    template = f"{z['interpretation']} Check the quotes before releasing it."
    facts = {**z["inputs"], "z": z["result"], "threshold": z["threshold"]}
    r = route_with_budget(run, "explain", cfg, Budget(run, cfg))
    if r.expert != "rules":
        try:
            reply = experts.claude_explain(facts, experts.load_prompt(cfg["prompts"]["explain"]), r.expert)
            log_usage(run, "act", "explain", r, "explain_v1", reply, "valid", 0, cfg)
            return reply.answer.explanation, r.expert
        except ExpertError as e:
            log_usage(run, "act", "explain", Route(r.expert, f"{r.reason}; failed: {e}"),
                      "explain_v1", None, "failed", 0, cfg)
            r = Route("rules", f"{r.expert} gave no usable answer")
    log_usage(run, "act", "explain", r, "template_v1", Reply(Explanation(explanation=template)), "valid", 0, cfg)
    return template, "rules"


def act(run: Run, cfg: dict, decision: dict) -> str:
    """Returns 'published' or 'held'."""
    row = run.start("act")
    if not decision["fired"]:
        run.run_sql("act", "UPDATE imports SET status = 'published', decided_by = 'agent', decided_at = ?"
                           " WHERE run_id = ?", (now(), run.run_id))
        run.finish(row, "ok", "published to gold views")
        return "published"
    z = decision["z"]
    run.run_sql("act", "UPDATE imports SET status = 'held', decided_at = ? WHERE run_id = ?",
                (now(), run.run_id))
    text, expert = explain(run, cfg, z)
    run.incident("anomaly", f"{run.file_name} held (z = {z['result']:.2f}): {text}")
    run.run_sql("act", "INSERT INTO review_queue VALUES (?, ?, NULL, ?, 'open', NULL, ?, NULL)",
                (run.run_id, run.file_name, f"anomaly hold: z = {z['result']:.2f}", now()))
    print(f"ALERT: {run.file_name} held out of gold. {text}\n"
          f"  A person decides: uv run python -m scripts.release {run.file_name} --by <name> [--reject]",
          flush=True)
    run.finish(row, "warning", f"held out of gold; incident opened; explanation by {expert}")
    return "held"
