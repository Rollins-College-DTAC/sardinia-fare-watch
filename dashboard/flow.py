"""The live flow chart: one Graphviz DOT graph built from run_log for one run."""

STEPS = [
    ("detect", "Detect", "Finds a new file in inbox/ and hashes it (SHA-256) so an exact copy is skipped."),
    ("land", "Land (TinyDB)", "Stores the raw records as-is in TinyDB and moves the file to processed/."),
    ("redact", "Redact", "Masks emails, phone numbers and traveler names before any model sees a record."),
    ("classify", "Classify", "The router picks Jev, Claude or rules to label category, urgency and injection risk."),
    ("extract", "Extract", "The router sends each record to Claude Haiku (Sonnet if unsure) or rules for typed values."),
    ("validate", "Validate", "Injections are quarantined; low-confidence records go to the review queue."),
    ("load", "Load (SQLite)", "Writes typed quotes and the import's lowest fare (USD) into SQLite."),
    ("decide", "Decide", "z-score of the import's lowest fare against the last 60 published imports."),
    ("act", "Act", "Publishes the import to the gold views, or holds it for a person."),
    ("analyze", "Analyze", "Recomputes the statistics on the published data."),
]
COLORS = {"waiting": "#e5e7eb", "running": "#93c5fd", "ok": "#86efac",
          "warning": "#fcd34d", "failed": "#fca5a5", "rejected": "#d1d5db"}
CHART = ["detect", "land", "redact", "classify", "extract", "validate", "load", "decide"]


def q(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def node(name: str, label: str, status: str, dashed: bool = False) -> str:
    style = "rounded,filled,dashed" if dashed else "rounded,filled"
    return f"  {name} [label={q(label)}, fillcolor={q(COLORS[status])}, style={q(style)}];"


def build_dot(steps: dict[str, dict], info: dict) -> str:
    """steps: run_log rows by step. info: file_name, classify_experts, extract_experts,
    z, threshold, import_status, decided_by."""
    names = dict((s, n) for s, n, _ in STEPS)
    lines = ["digraph {", "  rankdir=TB; nodesep=0.3; ranksep=0.45;",
             '  node [shape=box, fontname="Helvetica", fontsize=10];',
             '  edge [fontname="Helvetica", fontsize=9];']
    for step in CHART:
        label = names[step]
        if step == "detect":
            label += f"\n{info.get('file_name', '')}"
        elif step == "classify" and info.get("classify_experts"):
            label += f"\n{info['classify_experts']}"
        elif step == "extract" and info.get("extract_experts"):
            label += f"\n{info['extract_experts']}"
        elif step == "decide" and info.get("z") is not None:
            label += f"\n|z| = {abs(info['z']):.2f} vs {info['threshold']:g}"
        elif step == "decide" and "decide" in steps:
            label += "\nnot tested (short history)"
        lines.append(node(step, label, steps.get(step, {}).get("status") or "waiting"))

    status = info.get("import_status")
    act = steps.get("act", {}).get("status")
    published = status == "published"
    hold_status = {"held": "warning", "released": "ok", "rejected": "rejected"}.get(status, "waiting")
    hold_label = "Hold + alert"
    if status in ("released", "rejected"):
        hold_label += f"\n{status} by {info.get('decided_by') or '?'}"
    lines.append(node("publish", "Publish\n(gold views)", "ok" if published else "waiting", dashed=not published))
    lines.append(node("hold", hold_label, hold_status, dashed=hold_status == "waiting"))
    if act == "running":
        lines[-1] = node("hold", hold_label, "running")

    for a, b in zip(CHART, CHART[1:]):
        rows = steps.get(a, {}).get("rows_out")
        lines.append(f"  {a} -> {b}" + (f" [label={q(rows)}];" if rows is not None else ";"))
    lines.append(f"  decide -> publish [style={q('solid' if published else 'dashed')}];")
    lines.append(f"  decide -> hold [style={q('dashed' if published or hold_status == 'waiting' else 'solid')}];")
    # Two rows so the chart stays readable at laptop width.
    lines.append("  { rank=same; detect; land; redact; classify; extract; }")
    lines.append("  { rank=same; validate; load; decide; publish; }")
    lines.append("}")
    return "\n".join(lines)
