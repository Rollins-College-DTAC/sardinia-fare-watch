"""ETL steps 3-6 for one landed file: Redact, Classify, Extract, Validate.

Every model call goes through call_expert(), which checks the cache, calls the
expert the router chose, and writes one model_usage_log row. Each record ends as
ok, review (a person checks it) or quarantined (injection or no valid answer).
"""

import hashlib
import json
import time
import uuid
from datetime import date
from pathlib import Path

from tinydb import TinyDB

from agent import experts, rules
from agent.db import Run, now
from agent.experts import ExpertError, Reply
from agent.redact import redact_record
from agent.router import Route, route
from agent.schemas import Classification, FareQuote

SCHEMAS = {"classify": Classification, "extract": FareQuote, "escalate": FareQuote}


class Budget:
    def __init__(self, run: Run, cfg: dict):
        self.cfg = cfg["budget"]
        self.used_run = 0
        rows = run.run_sql(
            "classify",
            "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM model_usage_log WHERE called_at >= ?",
            (date.today().isoformat(),),
        )
        self.used_today = rows[0][0]
        self.incident_logged = False

    def left(self) -> bool:
        return (self.used_run < self.cfg["max_tokens_per_run"]
                and self.used_today < self.cfg["max_tokens_per_day"])

    def spend(self, tokens: int) -> None:
        self.used_run += tokens
        self.used_today += tokens


def log_usage(run: Run, step: str, task: str, r: Route, prompt_version: str, reply: Reply | None,
              outcome: str, pii: int, cfg: dict, latency_ms: int | None = None) -> None:
    if reply and reply.cached:
        r = Route(r.expert, r.reason + " (cache hit, no tokens)")
    tokens_in = reply.input_tokens if reply else 0
    tokens_out = reply.output_tokens if reply else 0
    price_in, price_out = cfg["prices_usd_per_million"].get(r.expert, [0, 0])
    run.conn.execute(
        "INSERT INTO model_usage_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex[:12], run.run_id, step, task, r.expert, r.reason, prompt_version,
         tokens_in, tokens_out, reply.latency_ms if reply else latency_ms,
         reply.confidence if reply else None,
         round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 6),
         int(pii > 0), outcome, now()),
    )
    run.conn.commit()


def call_expert(run: Run, cfg: dict, budget: Budget, task: str, r: Route, record: dict,
                prompt_version: str, pii: int, call) -> Reply | None:
    """Cached call to a model expert. Returns None if the expert gave no usable answer."""
    step = "classify" if task == "classify" else "extract"
    key = hashlib.sha256(
        f"{task}|{r.expert}|{prompt_version}|{json.dumps(record, sort_keys=True)}".encode()
    ).hexdigest()
    cached = run.run_sql(step, "SELECT output_json, confidence FROM model_cache WHERE cache_key = ?", (key,))
    if cached:
        return Reply(SCHEMAS[task].model_validate_json(cached[0][0]), confidence=cached[0][1], cached=True)
    start = time.perf_counter()
    try:
        reply = call()
    except ExpertError as e:
        log_usage(run, step, task, Route(r.expert, f"{r.reason}; failed: {e}"), prompt_version,
                  None, "failed", pii, cfg, round((time.perf_counter() - start) * 1000))
        return None
    budget.spend(reply.input_tokens + reply.output_tokens)
    run.run_sql(step, "INSERT OR REPLACE INTO model_cache VALUES (?, ?, ?, ?, ?)",
                (key, r.expert, reply.answer.model_dump_json(), reply.confidence, now()))
    return reply


def rules_reply(answer, start: float) -> Reply:
    conf = getattr(answer, "category_confidence", None)
    if conf is None:
        conf = 1.0 if answer.confidence == "high" else 0.5
    return Reply(answer, latency_ms=round((time.perf_counter() - start) * 1000), confidence=conf)


def route_with_budget(run: Run, task: str, cfg: dict, budget: Budget) -> Route:
    r = route(task, cfg, budget.left())
    if r.reason == "token budget reached" and not budget.incident_logged:
        run.incident("budget", f"token budget reached ({budget.used_run} this run, "
                               f"{budget.used_today} today); falling back to rules")
        budget.incident_logged = True
    return r


def classify(run, cfg, budget, record, pii, prompts) -> tuple[Classification, str, dict | None]:
    """Returns (answer, expert, Jev's category probabilities or None)."""
    r = route_with_budget(run, "classify", cfg, budget)
    if r.expert == "jev":
        version = Path(cfg["prompts"]["jev_questions"]).stem
        reply = call_expert(run, cfg, budget, "classify", r, record, version, pii,
                            lambda: experts.jev_classify(record, prompts["jev"], cfg["models"]["classify"],
                                                         cfg["thresholds"]["injection"]))
        if reply:
            log_usage(run, "classify", "classify", r, version, reply, "valid", pii, cfg)
            probs = reply.raw.get("answers", {}).get("category", {}).get("probabilities")
            return reply.answer, r.expert, probs
        r = Route(cfg["models"]["classify_fallback"] if experts.claude_available() else "rules",
                  "Jev gave no usable answer")
    if r.expert != "rules":
        version = Path(cfg["prompts"]["classify"]).stem
        reply = call_expert(run, cfg, budget, "classify", r, record, version, pii,
                            lambda: experts.claude_classify(record, prompts["classify"], r.expert))
        if reply:
            log_usage(run, "classify", "classify", r, version, reply, "valid", pii, cfg)
            return reply.answer, r.expert, None
        r = Route("rules", f"{r.expert} gave no usable answer")
    start = time.perf_counter()
    reply = rules_reply(rules.classify(record), start)
    log_usage(run, "classify", "classify", r, "rules_v1", reply, "valid", pii, cfg)
    return reply.answer, "rules", None


def extract(run, cfg, budget, record, pii, prompts) -> tuple[FareQuote | None, str, str]:
    """Returns (quote or None, expert, outcome) where outcome is valid, low or failed."""
    version = Path(cfg["prompts"]["extract"]).stem
    r = route_with_budget(run, "extract", cfg, budget)
    if r.expert != "rules":
        first = call_expert(run, cfg, budget, "extract", r, record, version, pii,
                            lambda: experts.claude_extract(record, prompts["extract"], r.expert))
        if first and first.answer.confidence == "high":
            log_usage(run, "extract", "extract", r, version, first, "valid", pii, cfg)
            return first.answer, r.expert, "valid"
        if first:
            log_usage(run, "extract", "extract", r, version, first, "escalated", pii, cfg)
        r2 = route_with_budget(run, "escalate", cfg, budget)
        if r2.expert != "rules":
            second = call_expert(run, cfg, budget, "escalate", r2, record, version, pii,
                                 lambda: experts.claude_extract(record, prompts["extract"], r2.expert))
            if second:
                ok = second.answer.confidence == "high"
                log_usage(run, "extract", "escalate", r2, version, second, "valid" if ok else "low", pii, cfg)
                return second.answer, r2.expert, "valid" if ok else "low"
        if first:
            return first.answer, r.expert, "low"
        log_usage(run, "extract", "extract", Route(r.expert, "no valid answer after escalation"),
                  version, None, "quarantined", pii, cfg)
        return None, r.expert, "failed"
    start = time.perf_counter()
    reply = rules_reply(rules.extract(record), start)
    log_usage(run, "extract", "extract", r, "rules_v1", reply, "valid", pii, cfg)
    return reply.answer, "rules", "valid" if reply.answer.confidence == "high" else "low"


def enrich_file(run: Run, records: list[dict], raw: TinyDB, cfg: dict) -> dict[str, int]:
    prompts = {"jev": json.loads(Path(cfg["prompts"]["jev_questions"]).read_text()),
               "classify": experts.load_prompt(cfg["prompts"]["classify"]),
               "extract": experts.load_prompt(cfg["prompts"]["extract"])}
    budget = Budget(run, cfg)

    row = run.start("redact")
    redacted = [redact_record(r) for r in records]
    masked = sum(n for _, n in redacted)
    run.finish(row, "ok", f"{masked} personal values masked before any model call",
               rows_in=len(records), rows_out=len(records))

    row = run.start("classify")
    classes = [classify(run, cfg, budget, rec, pii, prompts) for rec, pii in redacted]
    injections = sum(c.injection for c, _, _ in classes)
    run.finish(row, "warning" if injections else "ok",
               f"experts: {sorted({e for _, e, _ in classes})}; {injections} injection attempt(s)",
               rows_in=len(records), rows_out=len(records) - injections, rows_rejected=injections)

    row = run.start("extract")
    extractions = [(None, "-", "skipped") if c.injection else extract(run, cfg, budget, rec, pii, prompts)
                   for (rec, pii), (c, _, _) in zip(redacted, classes)]
    run.finish(row, "ok", f"experts: {sorted({e for _, e, o in extractions if o != 'skipped'})}",
               rows_in=len(records) - injections,
               rows_out=sum(q is not None for q, _, _ in extractions))

    row = run.start("validate")
    counts = {"ok": 0, "review": 0, "quarantined": 0}
    enriched = raw.table("enriched")
    threshold = cfg["thresholds"]["category_confidence"]
    for (rec, pii), (c, c_expert, probs), (q, q_expert, outcome) in zip(redacted, classes, extractions):
        quote_id = rules.normalize_keys(rec).get("quote_id")
        reasons = []
        if c.injection:
            status = "quarantined"
            reasons.append("record tries to give instructions")
            run.incident("injection", f"{quote_id} in {run.file_name}: quarantined, text kept as data")
        elif outcome == "failed":
            status = "quarantined"
            reasons.append("no valid extraction after escalation")
            run.incident("failure", f"{quote_id} in {run.file_name}: no valid extraction")
        else:
            if c.category_confidence < threshold:
                reasons.append(f"category confidence {c.category_confidence:.2f} < {threshold}")
            if outcome == "low":
                reasons.append("extraction confidence low")
            status = "review" if reasons else "ok"
        if status == "review":
            run.run_sql("validate",
                        "INSERT INTO review_queue VALUES (?, ?, ?, ?, 'open', NULL, ?, NULL)",
                        (run.run_id, run.file_name, quote_id, "; ".join(reasons), now()))
        enriched.insert({
            "run_id": run.run_id, "file_name": run.file_name, "file_sha256": run.file_sha256,
            "quote_id": quote_id, "record": rec, "pii_redacted": pii,
            "classification": {**c.model_dump(), "expert": c_expert, "probabilities": probs},
            "extraction": {**q.model_dump(mode="json"), "expert": q_expert} if q else None,
            "status": status, "reasons": reasons, "enriched_at": now(),
        })
        counts[status] += 1
    run.finish(row, "warning" if counts["review"] or counts["quarantined"] else "ok",
               f"{counts['ok']} ok, {counts['review']} to review queue, {counts['quarantined']} quarantined",
               rows_in=len(records), rows_out=counts["ok"],
               rows_rejected=counts["review"] + counts["quarantined"])
    return counts
