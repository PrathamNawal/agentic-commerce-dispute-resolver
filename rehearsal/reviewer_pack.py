"""Makes a blind review pack for two or three volunteers from the dev cases.

    python -m rehearsal.reviewer_pack --reviewers asha,ben

No labels, gold answers or suggestions go in, and held-out cases are never used.
"""

import argparse
import ast
import csv
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# An allow list, so a new field in the data cannot leak into the pack by accident.
SHOWN = ["case_ref", "merchant", "item", "amount_usd", "purchased_at", "buyer_agent", "agent_action_log", "complaint"]
ANSWERS = ["decision", "amount_usd_refunded", "note"]


def safe_cell(value):
    """Stops a spreadsheet from running text as a formula."""
    return "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def policy_text() -> str:
    """The platform handbook, read without importing the module (it pulls in a web search library)."""
    tree = ast.parse((ROOT / "src/tools/policy_search.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PLATFORM_POLICY_HANDBOOK":
            return "\n\n".join(f"## {k.replace('_', ' ')}\n\n{v}" for k, v in ast.literal_eval(node.value).items())
    raise SystemExit("policy handbook not found in src/tools/policy_search.py")


def pick_cases(disputes: list[dict], count: int, seed: int) -> list[dict]:
    dev = [d for d in disputes if d.get("split") == "dev"]
    return random.Random(seed).sample(dev, min(count, len(dev)))


def row(dispute: dict) -> dict:
    transaction = dispute["transaction"]
    values = [dispute["id"], dispute["merchant"], transaction["item"], transaction["amount_usd"],
              transaction["purchased_at"], dispute["buyer_agent"],
              " | ".join(dispute["agent_action_log"]), dispute["dispute_reason"]]
    return dict(zip(SHOWN, values))


def make_pack(disputes: list[dict], reviewers: list[str], out: Path, count: int = 20, seed: int = 1) -> list[Path]:
    if not 2 <= len(reviewers) <= 3 or len(set(reviewers)) != len(reviewers):
        raise SystemExit("give two or three different reviewer names")
    if not all(name.replace("-", "").isalnum() for name in reviewers):
        raise SystemExit("reviewer names may hold letters, digits and hyphens only")
    out.mkdir(parents=True, exist_ok=True)
    cases = pick_cases(disputes, count, seed)
    written = []
    for number, name in enumerate(reviewers):
        path = out / f"review-{name}.csv"
        if path.exists():
            raise SystemExit(f"{path} exists; it may hold answers, so it is not overwritten")
        shuffled = random.Random(seed + number + 1).sample(cases, len(cases))
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, SHOWN + ANSWERS, restval="")
            writer.writeheader()
            writer.writerows({k: safe_cell(v) for k, v in row(c).items()} for c in shuffled)
        written.append(path)
    (out / "instructions.md").write_text(
        "# Reviewing dispute cases\n\nAll cases are made up. Work alone and do not compare answers until everyone "
        "has finished.\n\nFor each row fill in `decision` (refund, replace or deny), `amount_usd_refunded` (only "
        "for a refund) and `note` (one sentence saying why). Leave `decision` empty to skip a case. Keep "
        "`case_ref` as it is and save as CSV.\n\n# Policy\n\n" + policy_text() + "\n")
    return written


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m rehearsal.reviewer_pack")
    parser.add_argument("--reviewers", required=True, help="two or three names, comma separated")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", type=Path, default=ROOT / "rehearsal/pack")
    args = parser.parse_args(argv)
    disputes = json.loads((ROOT / "data/disputes.json").read_text())
    for path in make_pack(disputes, args.reviewers.split(","), args.out, args.count, args.seed):
        print(path)


if __name__ == "__main__":
    main()
