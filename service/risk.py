"""Advice on how often claims from a customer with this history turn out unfounded. It decides nothing.

The model is logistic regression trained on made-up data (`python -m evals.risk_model`). Its
coefficients and the training feature distribution are in risk_model.json.
"""

import json
import math
from functools import lru_cache
from pathlib import Path

MODEL_PATH = Path(__file__).with_name("risk_model.json")
NOTE = "Trained on made-up data. Advice only."
MISSING = "Customer history is missing, so this is the average score. " + NOTE
# record["customer_history"] holds these; the amount comes from record["transaction"].
HISTORY = ("account_age_days", "orders_12m", "disputes_12m", "disputes_rejected_12m", "refunds_12m")
RAW = HISTORY + ("amount_usd",)


def features(raw: dict) -> list[float]:
    orders = raw["orders_12m"] + 1
    return [
        math.log1p(raw["account_age_days"]),
        math.log1p(raw["orders_12m"]),
        raw["disputes_12m"],
        raw["disputes_12m"] / orders,
        raw["disputes_rejected_12m"],
        raw["refunds_12m"] / orders,
        math.log1p(raw["amount_usd"]),
    ]


def predict(model: dict, raw: dict) -> float:
    z = model["intercept"] + sum(
        c * (x - m) / s for c, x, m, s in zip(model["coefficients"], features(raw), model["mean"], model["scale"]))
    return 1 / (1 + math.exp(-z))


@lru_cache(maxsize=1)
def _model() -> dict:
    return json.loads(MODEL_PATH.read_text())


def _raw(record) -> dict | None:
    try:
        raw = {name: record["customer_history"][name] for name in HISTORY}
        raw["amount_usd"] = record["transaction"]["amount_usd"]
    except (KeyError, TypeError):
        return None
    usable = all(type(v) in (int, float) and 0 <= v < 1e9 for v in raw.values())
    return raw if usable else None


def score(record: dict) -> dict:
    model, raw = _model(), _raw(record)
    if raw is None:
        return {"score": model["base_rate"], "note": MISSING}
    return {"score": round(predict(model, raw), 4), "note": NOTE}
