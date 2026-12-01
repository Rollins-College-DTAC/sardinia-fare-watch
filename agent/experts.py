"""Calls to the model experts: Jev (TypeSafe) and Claude.

Each call returns a Reply with the validated answer plus what model_usage_log needs.
The two low-level functions, jev_request() and claude_parse(), are the only places
that touch the network; tests replace them with recorded responses.
"""

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
import pydantic

from agent.schemas import URGENCY, Classification, Explanation, FareQuote

JEV_URL = "https://api.typesafe.ai/v1/systemone"


class ExpertError(Exception):
    """The expert gave no usable answer (refusal, invalid output, network or API error)."""


@dataclass
class Reply:
    answer: Classification | FareQuote
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    confidence: float | None = None
    raw: dict = field(default_factory=dict)
    cached: bool = False


def jev_available() -> bool:
    return bool(os.environ.get("TYPESAFE_API_KEY"))


def claude_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def jev_request(body: dict) -> dict:
    req = urllib.request.Request(
        JEV_URL, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {os.environ['TYPESAFE_API_KEY']}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise ExpertError(f"Jev HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise ExpertError(f"Jev request failed: {type(e).__name__}") from e


_client = None


def claude_parse(model: str, system: str, user: str, schema: type[pydantic.BaseModel]):
    """One structured-output call. Returns (parsed, input_tokens, output_tokens)."""
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    try:
        response = _client.messages.parse(
            model=model, max_tokens=4096, system=system,
            messages=[{"role": "user", "content": user}], output_format=schema,
        )
    except pydantic.ValidationError as e:
        raise ExpertError(f"invalid output: {e.error_count()} validation errors") from e
    except anthropic.APIStatusError as e:
        raise ExpertError(f"Claude API {e.status_code}") from e
    except anthropic.APIConnectionError as e:
        raise ExpertError("Claude connection failed") from e
    if response.stop_reason == "refusal":
        raise ExpertError("Claude declined the request")
    if response.parsed_output is None:
        raise ExpertError(f"no parsed output (stop_reason {response.stop_reason})")
    return response.parsed_output, response.usage.input_tokens, response.usage.output_tokens


def jev_classify(record: dict, questions: dict, model: str, injection_threshold: float) -> Reply:
    start = time.perf_counter()
    reply = jev_request({"model": model, "state": record, "questions": questions})
    latency = round((time.perf_counter() - start) * 1000)
    try:
        answers = reply["answers"]
        cat, urg, inj = answers["category"], answers["urgency"], answers["injection"]
        urgency = urg["score"]
        if isinstance(urgency, str):  # a label from the criteria list
            urgency = next(i for i, label in enumerate(URGENCY) if urgency.lower().startswith(label))
        answer = Classification(category=cat["choice"], category_confidence=cat["confidence"],
                                urgency=round(float(urgency)),
                                injection=float(inj["noul"]) >= injection_threshold)
    except (KeyError, TypeError, ValueError, StopIteration, pydantic.ValidationError) as e:
        raise ExpertError(f"unexpected Jev answer shape: {type(e).__name__}") from e
    return Reply(answer, latency_ms=latency, confidence=answer.category_confidence, raw=reply)


def claude_classify(record: dict, prompt: str, model: str) -> Reply:
    start = time.perf_counter()
    user = f"<record>\n{json.dumps(record, ensure_ascii=False)}\n</record>"
    answer, tokens_in, tokens_out = claude_parse(model, prompt, user, Classification)
    return Reply(answer, tokens_in, tokens_out, round((time.perf_counter() - start) * 1000),
                 confidence=answer.category_confidence)


def claude_extract(record: dict, prompt: str, model: str) -> Reply:
    start = time.perf_counter()
    user = f"<record>\n{json.dumps(record, ensure_ascii=False)}\n</record>"
    answer, tokens_in, tokens_out = claude_parse(model, prompt, user, FareQuote)
    return Reply(answer, tokens_in, tokens_out, round((time.perf_counter() - start) * 1000),
                 confidence=1.0 if answer.confidence == "high" else 0.5)


def claude_explain(facts: dict, prompt: str, model: str) -> Reply:
    """Numbers only go in (no record text), so there is nothing in the input to inject."""
    start = time.perf_counter()
    user = f"<facts>\n{json.dumps(facts)}\n</facts>"
    answer, tokens_in, tokens_out = claude_parse(model, prompt, user, Explanation)
    return Reply(answer, tokens_in, tokens_out, round((time.perf_counter() - start) * 1000))


def load_prompt(path: str) -> str:
    return Path(path).read_text()
