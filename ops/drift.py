"""Risk model checks. Reads service/risk_model.json (written by evals/risk_model.py).

    python ops/drift.py check [--records FILE]   # recent inputs vs training, by population stability index
    python ops/drift.py gate [--saved FILE]      # is this model no worse than the saved one and the baseline?

check reads the latest cases from DATABASE_URL unless --records (a JSON list) is given.
Exit 0 passed, 1 drifted or worse, 2 could not check (no file, no data, too few records).
"""

import argparse
import bisect
import json
import math
import os
import pathlib
import sys

MODEL = pathlib.Path(__file__).resolve().parents[1] / "service/risk_model.json"
PSI_LIMIT = 0.25  # common rule of thumb: under 0.1 stable, over 0.25 a real shift
MIN_RECORDS = 100
METRICS = {"log_loss": -1, "brier": -1, "auc": 1}  # 1: higher is better


def psi(expected: list[float], actual: list[float]) -> float:
    pairs = ((max(e, 1e-4), max(a, 1e-4)) for e, a in zip(expected, actual, strict=True))
    return sum((a - e) * math.log(a / e) for e, a in pairs)


def values(records: list[dict], name: str) -> list[float]:
    found = []
    for record in records:
        part = record.get("transaction" if name == "amount_usd" else "customer_history")
        value = part.get(name) if isinstance(part, dict) else None
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            found.append(value)
    return found


def check(model: dict, records: list[dict]) -> int:
    drifted = skipped = 0
    for name, train in model["training_distribution"]["features"].items():
        seen = values(records, name)
        if len(seen) < MIN_RECORDS:
            print(f"{name}: not checked, {len(seen)} of the {MIN_RECORDS} values needed")
            skipped += 1
            continue
        counts = [0] * len(train["bin_fractions"])
        for value in seen:
            counts[bisect.bisect_right(train["bin_edges"], value)] += 1
        score = psi(train["bin_fractions"], [c / len(seen) for c in counts])
        drifted += score > PSI_LIMIT
        print(f"{name}: PSI {score:.3f}" + (" DRIFTED" if score > PSI_LIMIT else ""))
    return 1 if drifted else 2 if skipped else 0


def gate(model: dict, saved: dict | None) -> int:
    """Uses the test results recorded in the files; both must come from the same test set."""
    new = model["final_test"]["model"]
    against = {"simple baseline": model["final_test"]["lookup_baseline"]}
    if saved:
        against["saved model"] = saved["final_test"]["model"]
    worse = [
        f"{metric} {new[metric]} is worse than the {who} ({old[metric]})"
        for who, old in against.items()
        for metric, sign in METRICS.items()
        if not (new[metric] - old[metric]) * sign >= 0  # a NaN also fails
    ]
    print("\n".join(worse) if worse else f"passed against: {', '.join(against)}")
    return 1 if worse else 0


def recent_records(limit: int = 1000) -> list[dict]:
    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5) as conn:
        return [row[0] for row in conn.execute("SELECT record FROM cases ORDER BY created_at DESC LIMIT %s", (limit,))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check", "gate"])
    parser.add_argument("--model", type=pathlib.Path, default=MODEL)
    parser.add_argument("--records", type=pathlib.Path)
    parser.add_argument("--saved", type=pathlib.Path)
    args = parser.parse_args(argv)
    try:
        model = json.loads(args.model.read_text())
        if args.command == "gate":
            return gate(model, json.loads(args.saved.read_text()) if args.saved else None)
        records = json.loads(args.records.read_text()) if args.records else recent_records()
        return check(model, records)
    except Exception as error:
        print(f"could not check: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
