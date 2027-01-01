"""The word-count classifier on the same held-out cases as the agents. Calls no model."""

import json
from pathlib import Path

from evals.baseline_classifier import build, rows_for, text
from evals.metrics import summarise

ROOT = Path(__file__).resolve().parent.parent.parent
cases = json.loads((ROOT / "data" / "disputes_v2_eval.json").read_text())
dev = [c for c in cases if c["split"] == "dev"]
held = [c for c in cases if c["split"] == "heldout"]
model = build().fit([text(c) for c in dev], [c["gold_fault"] for c in dev])
rows = rows_for(held, list(model.predict([text(c) for c in held])))
(ROOT / "evals" / "runs" / "baseline_classifier_v2.json").write_text(json.dumps({"n_train": len(dev), "heldout": summarise(rows), "heldout_rows": rows}, indent=1) + "\n")
print(len(dev), len(held), json.dumps(summarise(rows)))
