import copy
import json
import random

from ops import drift

EDGES = [10.0, 20.0, 30.0]
MODEL = {
    "final_test": {
        "model": {"log_loss": 0.35, "brier": 0.10, "auc": 0.69},
        "lookup_baseline": {"log_loss": 0.37, "brier": 0.11, "auc": 0.63},
    },
    "training_distribution": {"features": {"amount_usd": {"bin_edges": EDGES, "bin_fractions": [0.25] * 4}}},
}


def run(tmp_path, *args, model=MODEL, **files):
    for name, data in {"model": model, **files}.items():
        (tmp_path / name).write_text(json.dumps(data))
        args += (f"--{name}", str(tmp_path / name))
    return drift.main(list(args))


def records(low, high, n=2000):
    random.seed(1)
    return [{"transaction": {"amount_usd": random.uniform(low, high)}} for _ in range(n)]


def test_drift_exit_codes(tmp_path):
    assert run(tmp_path, "check", records=records(0, 40)) == 0
    assert run(tmp_path, "check", records=records(25, 60)) == 1
    assert run(tmp_path, "check", records=records(0, 40, n=5)) == 2
    assert drift.main(["check", "--model", str(tmp_path / "missing")]) == 2


def test_gate(tmp_path):
    def with_scores(**scores):
        new = copy.deepcopy(MODEL)
        new["final_test"]["model"].update(scores)
        return new

    assert run(tmp_path, "gate", saved=MODEL) == 0
    assert run(tmp_path, "gate", model=with_scores(auc=0.60)) == 1  # below the simple baseline
    assert run(tmp_path, "gate", model=with_scores(log_loss=0.36), saved=MODEL) == 1  # below the saved model
    assert run(tmp_path, "gate", model=with_scores(brier=float("nan"))) == 1
