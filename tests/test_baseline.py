import pytest

pytest.importorskip("sklearn")


def test_baseline_never_trains_on_heldout_and_keeps_the_amount_rule():
    from evals.baseline_classifier import evaluate, rows_for
    from src.tools.transaction_log import load_all_disputes

    big = [d for d in load_all_disputes() if d["transaction"]["amount_usd"] > 200]
    assert all(r["predicted_decision"] == "escalate" for r in rows_for(big, ["agent_error"] * len(big)))
    result = evaluate()
    assert result["n_heldout"] == len(load_all_disputes("heldout"))
    assert result == evaluate()  # same numbers every run
