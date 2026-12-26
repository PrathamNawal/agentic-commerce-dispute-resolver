"""Telemetry seam. Stage 4 replaces these stubs; the signatures are fixed by contracts/CONTRACT.md."""

from contextlib import contextmanager


@contextmanager
def span(name: str, **attrs):
    yield


def record_llm_call(
    *, case_id: str | None, step: str, model: str, input_tokens: int, output_tokens: int, duration_ms: float, error: str | None = None
) -> None:
    return None


def metrics_summary() -> dict:
    return {
        "cases": 0,
        "p95_case_ms": None,
        "tokens_per_case": None,
        "llm_errors": 0,
        "paid_plan_cost_usd_per_case": None,
    }
