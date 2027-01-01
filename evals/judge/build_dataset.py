"""Builds data/disputes_v2.json from the unlabelled cases and the judge's verdicts. Calls no model.

    python -m evals.judge.build_dataset cases.json
"""

import csv
import json
import random
import sys
from pathlib import Path

from evals.judge.tools import FIELDS, label, read_lines

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

cases = json.load(open(sys.argv[1]))
a, b, adj = (read_lines(str(HERE / n)) for n in ("pass_a.jsonl", "pass_b.jsonl", "adjudication.jsonl"))
out = []
for c in cases:
    i, amount = c["id"], c["transaction"]["amount_usd"]
    agreed = label(a[i], amount) == label(b[i], amount)
    assert agreed != (i in adj), f"{i}: adjudicate exactly the disagreements"
    verdict = a[i] if agreed else adj[i]
    out.append({
        **{k: c[k] for k in FIELDS},
        **label(verdict, amount),
        "gold_rationale": verdict["evidence"],
        "split": c["split"],
        "source": "written_by_ai",
        "labelled_by": "judge_agreed" if agreed else "judge_adjudicated",
        "contested": bool(not agreed and adj[i].get("contested")),
    })
(ROOT / "data" / "disputes_v2.json").write_text(json.dumps(out, indent=1) + "\n")

# A blank sample for a person to label without seeing the judge's answers.
sample = random.Random(7).sample([c for c in out if c["split"] == "heldout"], 30)
with open(HERE / "human_check_sample.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["id", "amount_usd", "action_log", "complaint", "your_decision (refund/replace/deny/escalate)"])
    for c in sorted(sample, key=lambda c: c["id"]):
        w.writerow([c["id"], c["transaction"]["amount_usd"], " | ".join(c["agent_action_log"]), c["dispute_reason"], ""])
print(len(out), "cases,", sum(c["contested"] for c in out), "contested")
