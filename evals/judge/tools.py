"""Blind packets for the judge, the escalation rule, and agreement figures. Calls no model."""

import argparse
import json
from collections import Counter

FIELDS = ("id", "buyer_agent", "merchant", "transaction", "agent_action_log", "dispute_reason")
REVIEW_THRESHOLD_USD = 200.0  # same as src/escalation_policy.py


def label(verdict: dict, amount: float) -> dict:
    """The gold label that follows from the judge's facts. Escalation is decided here, not by the judge."""
    rule = None
    if verdict["safety_risk"]:
        rule = "safety"
    elif verdict["fault"] in ("unclear", "disclosure_failure"):
        rule = "unclear" if verdict["fault"] == "unclear" else "disclosure"
    elif amount > REVIEW_THRESHOLD_USD:
        rule = "amount"
    return {
        "gold_resolution": "escalate" if rule else verdict["remedy"],
        "gold_fault": verdict["fault"],
        "escalation_rule": rule,
        "gold_safety_risk": verdict["safety_risk"],
    }


def kappa(a: list, b: list) -> float:
    """Cohen's kappa: agreement beyond what the two label frequencies would give by chance."""
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    chance = sum(ca[k] * cb[k] for k in ca) / (n * n)
    return 1.0 if chance == 1 else (observed - chance) / (1 - chance)


def read_lines(path: str) -> dict:
    with open(path) as f:
        return {row["id"]: row for row in map(json.loads, filter(str.strip, f))}


def compare(reference: dict, other: dict, ids: list) -> dict:
    out = {"n": len(ids)}
    for key in ("gold_resolution", "gold_fault", "gold_safety_risk"):
        a, b = [reference[i][key] for i in ids], [other[i][key] for i in ids]
        out[key] = {"agree": sum(x == y for x, y in zip(a, b)), "kappa": round(kappa(a, b), 3)}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cases", help="JSON list of cases")
    p.add_argument("--packet", help="write the blind fields here")
    p.add_argument("--verdicts", nargs="+", help="one JSONL file per judge pass")
    args = p.parse_args()
    cases = json.load(open(args.cases))
    if args.packet:
        with open(args.packet, "w") as f:
            f.writelines(json.dumps({k: c[k] for k in FIELDS}) + "\n" for c in cases)
    if args.verdicts:
        passes = []
        for path in args.verdicts:
            verdicts = read_lines(path)
            passes.append({c["id"]: label(verdicts[c["id"]], c["transaction"]["amount_usd"]) for c in cases})
        if "gold_resolution" in cases[0]:
            human = {c["id"]: c for c in cases}
            for split in sorted({c["split"] for c in cases}):
                ids = [c["id"] for c in cases if c["split"] == split]
                for n, run in enumerate(passes, 1):
                    print(f"pass {n} vs human, {split}:", compare(human, run, ids))
                    for i in ids:
                        if run[i]["gold_resolution"] != human[i]["gold_resolution"]:
                            print(f"    {i}: human={human[i]['gold_resolution']} judge={run[i]['gold_resolution']}")
        if len(passes) > 1:
            print("pass 1 vs pass 2:", compare(passes[0], passes[1], [c["id"] for c in cases]))


if __name__ == "__main__":
    main()
