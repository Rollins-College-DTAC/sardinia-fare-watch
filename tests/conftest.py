import pytest

from agent import experts


@pytest.fixture(autouse=True)
def no_live_model_calls(monkeypatch):
    """Tests never call a live API: keys are removed unless a test sets fakes on purpose."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("KILL_SWITCH", raising=False)

    def blocked(*args, **kwargs):
        raise AssertionError("live model call in a test")

    monkeypatch.setattr(experts, "jev_request", blocked)
    monkeypatch.setattr(experts, "claude_parse", blocked)
