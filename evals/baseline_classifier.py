"""The simple alternative the four-agent chain has to beat.

TF-IDF plus logistic regression guesses who is at fault. A fixed rule then turns that into an
outcome, using the same $200 limit. It costs nothing and runs in under a second.

    uv run --extra dev evals/baseline_classifier.py

Trained on the dev split only and scored once on held-out. Settings are scikit-learn defaults
apart from word pairs and class balancing; nothing was tuned on held-out cases.
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline

from evals.metrics import summarise
from src.escalation_policy import REVIEW_THRESHOLD_USD
from src.tools.transaction_log import load_all_disputes

OUTCOME = {"agent_error": "refund", "merchant_error": "replace", "buyer_remorse": "refund", "unclear": "escalate",
           "disclosure_failure": "escalate"}


def text(dispute: dict) -> str:
    return " ".join([*dispute["agent_action_log"], dispute["dispute_reason"]])


def build():
    return make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True),
        LogisticRegression(class_weight="balanced", max_iter=1000),
    )


def rows_for(disputes: list[dict], faults: list[str]) -> list[dict]:
    return [
        {
            "dispute_id": d["id"],
            "gold_resolution": d["gold_resolution"],
            "gold_fault": d["gold_fault"],
            "fault_hypothesis": fault,
            "predicted_decision": "escalate" if d["transaction"]["amount_usd"] > REVIEW_THRESHOLD_USD else OUTCOME[fault],
        }
        for d, fault in zip(disputes, faults)
    ]


def evaluate() -> dict:
    labelled = load_all_disputes("dev")
    heldout = load_all_disputes("heldout")
    x, y = [text(d) for d in labelled], [d["gold_fault"] for d in labelled]
    # Three folds, because the rarest fault has only three dev cases.
    folds = StratifiedKFold(n_splits=3, shuffle=True, random_state=0)
    cross_val = cross_val_predict(build(), x, y, cv=folds)
    majority = Counter(y).most_common(1)[0][0]
    dev_rows = rows_for(labelled, list(cross_val))
    heldout_rows = rows_for(heldout, list(build().fit(x, y).predict([text(d) for d in heldout])))
    return {
        "n_train": len(labelled),
        "n_heldout": len(heldout),
        "dev_cross_validated": summarise(dev_rows),
        "heldout": summarise(heldout_rows),
        "heldout_always_most_common_fault": summarise(rows_for(heldout, [majority] * len(heldout))),
        # per case, so evals/compare.py can pair these with agent runs
        "dev_rows": dev_rows,
        "heldout_rows": heldout_rows,
    }


if __name__ == "__main__":
    result = evaluate()
    out = ROOT / "evals" / "runs" / "baseline_classifier.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if not k.endswith("_rows")}, indent=2))
