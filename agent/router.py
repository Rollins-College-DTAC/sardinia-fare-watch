"""The mixture-of-experts router: picks one expert per task and says why.

This is an application-level router of expert models (the same idea as an MoE
gate inside a large model, but choosing between whole models and logged per call).
"""

from dataclasses import dataclass

from agent.experts import claude_available, jev_available


@dataclass
class Route:
    expert: str  # "jev", a Claude model name, or "rules"
    reason: str


def route(task: str, cfg: dict, budget_left: bool) -> Route:
    """task: classify, extract, escalate or explain."""
    models = cfg["models"]
    if cfg["switches"]["kill_switch"]:
        return Route("rules", "kill switch is on")
    if not budget_left:
        return Route("rules", "token budget reached")
    if task == "classify":
        if jev_available():
            return Route("jev", "classification: Jev is fast, cheap and returns calibrated probabilities")
        if claude_available():
            return Route(models["classify_fallback"], "no TYPESAFE_API_KEY: Claude answers the Jev questions")
        return Route("rules", "no model keys set")
    if not claude_available():
        return Route("rules", "no ANTHROPIC_API_KEY")
    if task == "extract":
        return Route(models["extract"], "extraction needs a model that can write values; Jev only chooses")
    if task == "escalate":
        return Route(models["escalate"], "first extraction was low confidence or invalid")
    if task == "explain":
        return Route(models["explain"], "a held import needs a plain-English explanation for the reviewer")
    raise ValueError(f"unknown task {task!r}")
