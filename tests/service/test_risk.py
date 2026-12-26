import json

import pytest

from evals import risk_model
from service import risk

GOOD = {"account_age_days": 900, "orders_12m": 20, "disputes_12m": 0, "disputes_rejected_12m": 0,
        "refunds_12m": 0}
BAD = {"account_age_days": 10, "orders_12m": 6, "disputes_12m": 4, "disputes_rejected_12m": 3,
       "refunds_12m": 1}


def record(history, amount=80.0):
    return {"transaction": {"amount_usd": amount}, "customer_history": history}


def test_history_moves_the_score():
    low, high = risk.score(record(GOOD)), risk.score(record(BAD))
    assert 0 <= low["score"] < high["score"] <= 1
    assert low["note"] == high["note"] == "Trained on made-up data. Advice only."


@pytest.mark.parametrize("bad", [
    {}, None, {"transaction": {"amount_usd": 5}}, record(None), record({"orders_12m": 1}),
    record({**GOOD, "orders_12m": -1}), record({**GOOD, "orders_12m": "3"}), record(GOOD, float("nan")),
])
def test_missing_or_unusable_history_is_neutral(bad):
    result = risk.score(bad)
    assert result["score"] == json.loads(risk.MODEL_PATH.read_text())["base_rate"]
    assert "history is missing" in result["note"]


def test_saved_model_is_reproducible_and_beats_the_lookup():
    saved, fresh = json.loads(risk.MODEL_PATH.read_text()), risk_model.train()
    assert fresh["coefficients"] == pytest.approx(saved["coefficients"], rel=1e-3)
    assert fresh["final_test"] == saved["final_test"]
    result = saved["final_test"]
    assert result["model"]["log_loss"] < result["lookup_baseline"]["log_loss"]
    assert set(saved["training_distribution"]["features"]) == set(risk.RAW)
