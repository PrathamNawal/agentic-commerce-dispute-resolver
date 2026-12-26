"""Make up customer histories, train the risk model on them and test it. `python -m evals.risk_model`

How the data is made up (nothing here comes from real customers):
- account age: exponential, mean 500 days. Orders in 12 months: Poisson with a per-customer gamma rate.
- each customer has a hidden tendency to claim wrongly, Beta(1, 9); 6% are replaced by Beta(5, 4).
- disputes: Binomial(orders, 0.04 + 0.5 * tendency). Rejected disputes: Binomial(disputes, tendency).
  Refunds: rejected ones excluded, Binomial of the remaining disputes plus a few goodwill refunds.
- order amount: log-normal, median about 60 USD.
- label "this claim was unfounded": Bernoulli of the hidden tendency, pushed up for new accounts with
  large amounts (an interaction the linear model only partly captures).
Train and final test sets come from different seeds. Nothing is tuned, so there is no validation set.
The baseline looks up the training unfounded rate by number of past disputes (0, 1, 2, 3 or more).
"""

import json

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from service import risk

TRAIN_SEED, TEST_SEED = 1, 2
TRAIN_ROWS, TEST_ROWS = 5000, 3000


def make(seed: int, n: int) -> tuple[list[dict], np.ndarray]:
    rng = np.random.default_rng(seed)
    age = rng.exponential(500, n).astype(int)
    orders = rng.poisson(rng.gamma(2, 4, n))
    tendency = np.where(rng.random(n) < 0.06, rng.beta(5, 4, n), rng.beta(1, 9, n))
    disputes = rng.binomial(orders, 0.04 + 0.5 * tendency)
    rejected = rng.binomial(disputes, tendency)
    refunds = rng.binomial(disputes - rejected, 0.8) + rng.binomial(orders, 0.03)
    amount = np.round(rng.lognormal(np.log(60), 0.9, n), 2)
    chance = np.clip(tendency + 0.2 * ((age < 60) & (amount > 120)), 0, 1)
    labels = rng.binomial(1, chance)
    columns = (age, orders, disputes, rejected, refunds, amount)
    rows = [dict(zip(risk.RAW, (v.item() for v in values))) for values in zip(*columns)]
    return rows, labels


def lookup_baseline(rows, labels):
    bucket = np.array([min(r["disputes_12m"], 3) for r in rows])
    table = {b: float(labels[bucket == b].mean()) for b in range(4)}
    return lambda row: table[min(row["disputes_12m"], 3)]


def measure(labels, predicted) -> dict:
    return {"log_loss": round(float(log_loss(labels, predicted)), 4),
            "brier": round(float(brier_score_loss(labels, predicted)), 4),
            "auc": round(float(roc_auc_score(labels, predicted)), 4)}


def distribution(values: np.ndarray) -> dict:
    """Decile bins: Stage 4 compares live fractions against these to spot drift."""
    edges = np.unique(np.quantile(values, np.linspace(0.1, 0.9, 9)))
    counts = np.bincount(np.searchsorted(edges, values, side="right"), minlength=len(edges) + 1)
    return {"mean": round(float(values.mean()), 4), "std": round(float(values.std()), 4),
            "bin_edges": edges.round(4).tolist(), "bin_fractions": (counts / len(values)).round(4).tolist()}


def train() -> dict:
    rows, labels = make(TRAIN_SEED, TRAIN_ROWS)
    test_rows, test_labels = make(TEST_SEED, TEST_ROWS)
    x = np.array([risk.features(r) for r in rows])
    mean, scale = x.mean(axis=0), x.std(axis=0)
    fitted = LogisticRegression(max_iter=1000).fit((x - mean) / scale, labels)
    model = {
        "description": "Logistic regression on made-up data; see evals/risk_model.py",
        "intercept": float(fitted.intercept_[0]), "coefficients": fitted.coef_[0].tolist(),
        "mean": mean.tolist(), "scale": scale.tolist(), "base_rate": round(float(labels.mean()), 4),
    }
    baseline = lookup_baseline(rows, labels)
    model["final_test"] = {
        "rows": TEST_ROWS,
        "model": measure(test_labels, [risk.predict(model, r) for r in test_rows]),
        "lookup_baseline": measure(test_labels, [baseline(r) for r in test_rows]),
    }
    model["training_distribution"] = {
        "rows": TRAIN_ROWS,
        "features": {name: distribution(np.array([r[name] for r in rows])) for name in risk.RAW},
    }
    return model


if __name__ == "__main__":
    trained = train()
    risk.MODEL_PATH.write_text(json.dumps(trained, indent=1) + "\n")
    print(json.dumps(trained["final_test"]))
