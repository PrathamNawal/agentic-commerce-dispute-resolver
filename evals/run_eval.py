"""Runs the full pipeline over a labelled split and saves every raw output.

    uv run evals/run_eval.py --no-cache                    # the 30 dev cases, live
    uv run evals/run_eval.py --no-cache --original         # only the first 10, comparable to v1.0
    uv run evals/run_eval.py --no-cache --split heldout    # final score; never tune against this
    uv run evals/run_eval.py --resume evals/runs/<file>    # continue after a free quota resets

The file is rewritten after every case, so running out of quota loses nothing. Commit the
files in evals/runs/: a score without its raw outputs cannot be checked.
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv()  # must run before importing src.* — src.observability reads Langfuse env vars at import time
os.environ.setdefault("GROQ_MAX_RETRIES", "8")  # wait out per-minute limits

from evals.metrics import summarise
from src.exceptions import CapacityExhaustedError
from src.model_config import default_groq_model
from src.orchestrator import resolve_dispute
from src.tools.transaction_log import load_all_disputes

RUNS_DIR = ROOT / "evals" / "runs"


def code_version() -> str:
    """Fingerprint of the prompts, code and cases. Unlike a commit id, committing a run file
    does not change it, so a half-finished run can be committed and still be resumed."""
    digest = hashlib.sha256()
    for path in sorted([*(ROOT / "src").rglob("*.py"), ROOT / "data" / "disputes.json"]):
        digest.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()[:12]


def score_dispute(dispute: dict, run: dict) -> dict:
    result = resolve_dispute(
        dispute["id"], model_id=run["model_id"], use_cache=run["cache_used"], allow_fallback=run["fallback_allowed"]
    )
    outcome = "escalate" if result.escalation.required else result.resolution.decision
    return {
        "dispute_id": dispute["id"],
        "gold_resolution": dispute["gold_resolution"],
        "predicted_decision": outcome,
        "suggested_decision": result.resolution.decision,
        "decision_match": outcome == dispute["gold_resolution"],
        "gold_fault": dispute["gold_fault"],
        "fault_hypothesis": result.intake.fault_hypothesis,
        "gold_safety_risk": dispute["gold_safety_risk"],
        "safety_risk": result.intake.safety_risk,
        "rules_fired": result.escalation.rules_fired,
        "model_flagged": result.escalation.model_flagged,
        "review_score": result.review.score,
        "served_by": result.served_by,
        "raw": {
            "intake": result.intake.model_dump(),
            "policy": result.policy.model_dump(),
            "resolution": result.resolution.model_dump(),
            "review": result.review.model_dump(),
        },
    }


def save(run: dict, path: Path) -> None:
    rows = run["rows"]
    run["n_completed"] = len(rows)
    run["complete"] = len(rows) == run["n_disputes"]
    run.update(summarise(rows))
    run["avg_reviewer_score"] = sum(r["review_score"] for r in rows) / len(rows) if rows else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2) + "\n")


def run_eval(run: dict, path: Path) -> dict:
    """Scores every case in run["dispute_ids"] that has no row yet, saving after each one."""
    disputes = {d["id"]: d for d in load_all_disputes()}
    done = {r["dispute_id"] for r in run["rows"]}
    for dispute_id in run["dispute_ids"]:
        if dispute_id in done:
            continue
        try:
            row = score_dispute(disputes[dispute_id], run)
        except CapacityExhaustedError as e:
            print(f"\nOut of free quota at {dispute_id}. Continue later with --resume {path}\n{e}", file=sys.stderr)
            break
        run["rows"].append(row)
        save(run, path)
        print(f"  [{'PASS' if row['decision_match'] else 'FAIL'}] {dispute_id}: "
              f"gold={row['gold_resolution']} predicted={row['predicted_decision']}", flush=True)
    if not run["rows"]:
        sys.exit("No case finished, so nothing was saved.")
    save(run, path)
    return run


def new_run(split: str, original: bool, model_id: str, use_cache: bool, allow_fallback: bool) -> dict:
    disputes = [d for d in load_all_disputes(split) if not original or d["source"] == "original"]
    return {
        "model_id": model_id,
        "split": split,
        "code_version": code_version(),
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cache_used": use_cache,
        "fallback_allowed": allow_fallback,
        "n_disputes": len(disputes),
        "dispute_ids": [d["id"] for d in disputes],
        "rows": [],
    }


def gate_failures(run: dict, min_accuracy: float | None, min_recall: float | None) -> list[str]:
    failures = [] if run["complete"] else [f"only {run['n_completed']} of {run['n_disputes']} cases finished"]
    for name, floor in (("decision_accuracy", min_accuracy), ("must_escalate_recall", min_recall)):
        if floor is not None and (run[name] is None or run[name] < floor):
            failures.append(f"{name} is {run[name]}, below {floor}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "heldout"], default="dev")
    parser.add_argument("--original", action="store_true", help="Only the 10 cases behind the v1.0 score")
    parser.add_argument("--model", default=None, help="Groq model id (default: src/model_config.py)")
    parser.add_argument("--no-cache", action="store_true", help="Force live calls, bypassing the response cache")
    parser.add_argument("--allow-fallback", action="store_true", help="Let other providers answer; mixes models")
    parser.add_argument("--resume", type=Path, help="Continue an unfinished run file")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--min-accuracy", type=float, default=None, help="Exit 1 if decision accuracy is lower")
    parser.add_argument("--min-recall", type=float, default=None, help="Exit 1 if must-escalate recall is lower")
    args = parser.parse_args()

    if args.resume:
        run, path = json.loads(args.resume.read_text()), args.resume
        if code_version() != run["code_version"]:
            parser.error(f"that run used code {run['code_version']}, but this is {code_version()}; start a new run")
    else:
        run = new_run(args.split, args.original, args.model or default_groq_model(), not args.no_cache, args.allow_fallback)
        stamp = run["run_at"][:16].replace(":", "").replace("-", "")
        path = args.out or RUNS_DIR / f"eval_{stamp}_{run['split']}_{run['model_id'].replace('/', '_')}.json"

    run = run_eval(run, path)

    def pct(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.0%}"

    print(f"\nModel: {run['model_id']}   split: {run['split']}   code: {run['code_version']}")
    print(f"Cases finished: {run['n_completed']} of {run['n_disputes']}")
    print(f"Decision accuracy: {pct(run['decision_accuracy'])}")
    print(f"Must-escalate cases sent to a person: {pct(run['must_escalate_recall'])}  missed: {run['missed_escalations']}")
    print(f"Needless escalations: {pct(run['needless_escalation_rate'])}")
    print(f"Fault accuracy: {pct(run['fault_accuracy'])}\nSaved to {path}")

    failures = gate_failures(run, args.min_accuracy, args.min_recall)
    for failure in failures:
        print(f"GATE: {failure}", file=sys.stderr)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
