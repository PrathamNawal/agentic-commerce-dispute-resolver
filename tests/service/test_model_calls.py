"""Failed model calls must be counted, whether they raise or come back as an error string."""

from types import SimpleNamespace

import pytest

from service import graph
from src.schemas import PolicyFinding

GOOD = PolicyFinding(applicable_policy="p", policy_source="s", supports_resolution="refund", confidence="high")


def boom(_):
    raise TimeoutError("buyer text must not be kept")


@pytest.mark.parametrize("run,error", [
    (lambda _: SimpleNamespace(content=GOOD, model="m", metrics=None), None),
    (lambda _: SimpleNamespace(content="rate limit", model="m", metrics=None), "UnexpectedAnswer"),
    (boom, "TimeoutError"),
])
def test_every_call_is_recorded_with_its_outcome(monkeypatch, run, error):
    calls = []
    monkeypatch.setattr(graph.telemetry, "record_llm_call", lambda **kw: calls.append(kw))
    monkeypatch.setattr("src.orchestrator.available_fallback_providers", lambda: [])
    try:
        graph._live("c1", "policy", lambda provider: SimpleNamespace(run=run), "prompt", PolicyFinding)
        assert error is None
    except Exception:
        assert error
    assert [c["error"] for c in calls] == [error]
