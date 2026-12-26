"""Compares saved agent runs with the classifier baseline, without any model call.

    uv run evals/compare.py evals/runs/eval_*.json

Every score is recomputed on the case ids that all runs and the baseline share, against the
labels in data/disputes.json. Prints a Markdown report and writes it to --out.
"""

import argparse
import json
import sys
from math import comb, sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.metrics import summarise
from src.tools.transaction_log import load_all_disputes

RUNS_DIR = ROOT / "evals" / "runs"
ALPHA = 0.05


def wilson(rate: float, n: int, z: float = 1.959964) -> tuple[float, float]:
    """95% Wilson score interval for a proportion seen on n cases."""
    centre = rate + z * z / (2 * n)
    half = z * sqrt(rate * (1 - rate) / n + z * z / (4 * n * n))
    scale = 1 + z * z / n
    return max(0.0, (centre - half) / scale), min(1.0, (centre + half) / scale)


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar p-value from the two counts of cases only one side got right."""
    n = only_a + only_b
    return min(1.0, 2 * sum(comb(n, k) for k in range(min(only_a, only_b) + 1)) / 2**n)


def mixing_problems(runs: list[dict]) -> list[str]:
    models = {r["model_id"] for r in runs}
    for run in runs:
        for row in run["rows"]:
            # served_by looks like "groq/<model_id>"; a fallback provider shows up here
            models |= {m.removeprefix("groq/") for m in row.get("served_by", {}).values()}
    codes = {r["code_version"] for r in runs}
    problems = []
    if len(models) > 1:
        problems.append(f"different models: {', '.join(sorted(models))}")
    if len(codes) > 1:
        problems.append(f"different code versions: {', '.join(sorted(codes))}")
    return problems


def _pct(value: float) -> str:
    return f"{value:.0%}"


def _score_line(name: str, values: list[float], n: int) -> str:
    mean = sum(values) / len(values)
    low, high = wilson(mean, n)
    spread = f" (runs {_pct(min(values))} to {_pct(max(values))})" if len(values) > 1 else ""
    return f"- {name}: {_pct(mean)}{spread}, 95% interval {_pct(low)} to {_pct(high)}, n={n}"


def compare(run_paths: list[Path], baseline_path: Path, allow_mixed: bool = False) -> str:
    """The Markdown report. Raises ValueError when the inputs cannot be compared fairly."""
    runs = [json.loads(Path(p).read_text()) for p in run_paths]
    baseline = json.loads(Path(baseline_path).read_text())
    if "dev_rows" not in baseline:
        raise ValueError("the baseline file has no per-case rows; run evals/baseline_classifier.py again")
    problems = mixing_problems(runs)
    if problems and not allow_mixed:
        raise ValueError(f"not mixing runs with {'; '.join(problems)} (--allow-mixed to override)")

    disputes = {d["id"]: d for d in load_all_disputes()}
    base = {r["dispute_id"]: r for r in baseline["dev_rows"] + baseline["heldout_rows"]}
    agent = [{r["dispute_id"]: r for r in run["rows"]} for run in runs]
    ids = sorted(set(base).intersection(disputes, *agent))
    if not ids:
        raise ValueError("no case id is shared by every run and the baseline")
    dropped = sorted(set().union(*agent) - set(ids))

    def relabel(rows: dict) -> list[dict]:  # both sides are judged by today's labels
        return [rows[i] | {k: disputes[i][k] for k in ("gold_resolution", "gold_fault")} for i in ids]

    base_rows = relabel(base)
    agent_rows = [relabel(rows) for rows in agent]
    base_score = summarise(base_rows)
    scores = [summarise(rows) for rows in agent_rows]
    n_must = sum(disputes[i]["gold_resolution"] == "escalate" for i in ids)
    heldout = [i for i in ids if disputes[i]["split"] == "heldout"]
    unreviewed = [
        i for i in ids if disputes[i]["source"] != "original" and not disputes[i].get("label_reviewed")
    ]

    lines = ["# Agents against the classifier", ""]
    if set(unreviewed) & set(heldout):
        lines += ["**NOT QUOTABLE: held-out labels below have not been reviewed by a person.**", ""]
    lines.append(f"{len(ids)} shared cases ({len(ids) - len(heldout)} dev, {len(heldout)} held-out), "
                 f"{len(runs)} agent run(s).")
    for path, run in zip(run_paths, runs):
        lines.append(f"- {Path(path).name}: {run['model_id']}, code {run['code_version']}, "
                     f"{len(run['rows'])} of {run['n_disputes']} cases")

    notes = [f"Mixed on request: {p}." for p in problems]
    if dropped:
        notes.append(f"Left out, not in every run and the baseline: {', '.join(dropped)}.")
    if any(len(run["rows"]) < run["n_disputes"] for run in runs):
        notes.append("A run is unfinished, so the shared cases may not be a fair sample of the split.")
    if len(runs) > 1 and any(run.get("cache_used") for run in runs):
        notes.append("A run used the response cache, so the repeats may not be independent.")
    relabelled = sorted({i for rows in agent for i in ids if rows[i]["gold_resolution"] != disputes[i]["gold_resolution"]})
    if relabelled:
        notes.append(f"Relabelled since the run and scored with today's label: {', '.join(relabelled)}.")
    if len(heldout) < len(ids):
        notes.append("Dev cases are the ones prompts were tuned on; the classifier's dev answers are cross-validated.")
    if notes:
        lines += ["", "## Read first", ""] + [f"- {note}" for note in notes]

    for title, group, size in (("Agents", scores, len(ids)), ("Classifier", [base_score], len(ids))):
        lines += ["", f"## {title}", "",
                  _score_line("Decision accuracy", [s["decision_accuracy"] for s in group], size)]
        if n_must:
            lines.append(_score_line("Must-escalate recall", [s["must_escalate_recall"] for s in group], n_must))
        else:
            lines.append("- Must-escalate recall: no such case in this set")
    if len(runs) > 1:
        lines += ["", "Repeats are averaged; intervals count each case once, not once per run."]

    lines += ["", "## Paired on decision (exact McNemar)", ""]
    winners = []
    for path, rows in zip(run_paths, agent_rows):
        right = [(a["predicted_decision"] == a["gold_resolution"], b["predicted_decision"] == b["gold_resolution"])
                 for a, b in zip(rows, base_rows)]
        only_agent = sum(a and not b for a, b in right)
        only_base = sum(b and not a for a, b in right)
        p = mcnemar_exact(only_agent, only_base)
        lines.append(f"- {Path(path).name}: only agents right {only_agent}, only classifier right {only_base}, p={p:.3f}")
        winners.append(None if p >= ALPHA else "agents" if only_agent > only_base else "classifier")

    lines += ["", "## Verdict", ""]
    if winners[0] and len(set(winners)) == 1:
        lines.append(f"The {winners[0]} got more decisions right in every run (p < {ALPHA}).")
    else:
        lines.append(f"**The sample is too small to call a winner** on {len(ids)} cases: "
                     f"not every run shows the same difference at p < {ALPHA}. "
                     "This does not show the two are equal.")

    if unreviewed:
        lines += ["", "## Labels not reviewed", "",
                  f"{len(unreviewed)} case(s) lack `label_reviewed`: {', '.join(unreviewed)}.",
                  "A held-out score is not quotable until they are reviewed."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path, help="Saved agent runs (evals/runs/eval_*.json)")
    parser.add_argument("--baseline", type=Path, default=RUNS_DIR / "baseline_classifier.json")
    parser.add_argument("--allow-mixed", action="store_true", help="Compare different models or code versions")
    parser.add_argument("--out", type=Path, default=RUNS_DIR / "comparison.md")
    args = parser.parse_args()
    try:
        report = compare(args.runs, args.baseline, args.allow_mixed)
    except ValueError as e:
        parser.error(str(e))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
