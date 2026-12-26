"""Plans a set of eval runs around a daily free request quota. Calls no model.

    uv run evals/plan_runs.py --runs 3                  # three repeats of the dev split
    uv run evals/plan_runs.py --split heldout --runs 3

Run it again on any day: it reads the run files already saved and plans only what is left.
The day count is a floor, because retries and a case cut off by the quota cost requests too.
"""

import argparse
import json
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evals.run_eval import code_version, new_run
from src.model_config import default_groq_model

RUNS_DIR = Path("evals") / "runs"  # relative, so the printed commands work from the repo root


def plan(remaining: list[int], per_day: int) -> list[list[int]]:
    """Which runs (by index) to work on each day, given the cases each still needs."""
    days, room = [], 0
    for index, cases in enumerate(remaining):
        while cases:
            if not room:
                days.append([])
                room = per_day
            days[-1].append(index)
            taken = min(cases, room)
            cases, room = cases - taken, room - taken
    return days


def report(split: str, runs: int, quota: int, per_case: int, original: bool = False,
           model: str | None = None, tag: str = "planned", runs_dir: Path = RUNS_DIR) -> str:
    """The plan as text. Raises ValueError when it cannot be carried out."""
    per_day = quota // per_case if per_case > 0 else 0
    if runs < 1 or per_day < 1:
        raise ValueError("need at least one run and a quota that covers one case")
    size = new_run(split, original, model or "", False, False)["n_disputes"]
    if not size:
        raise ValueError(f"there are no cases in that selection of the {split} split")
    wanted = model or default_groq_model()
    suffix = "_original" if original else ""
    paths = [runs_dir / f"eval_{tag}_{split}{suffix}_run{i + 1}.json" for i in range(runs)]
    saved = {p: json.loads(p.read_text()) for p in paths if p.exists()}
    remaining = [saved[p]["n_disputes"] - saved[p]["n_completed"] if p in saved else size for p in paths]
    if any(remaining):  # compare.py refuses mixed runs, so do not spend quota making them
        for path, run in saved.items():
            if run["code_version"] != code_version():
                raise ValueError(f"{path} used code {run['code_version']}, now {code_version()}; use a new --tag")
            if run.get("model_id", wanted) != wanted:
                raise ValueError(f"{path} used model {run['model_id']}, not {wanted}; "
                                 "pass that --model or use a new --tag")

    days = plan(remaining, per_day)
    lines = [f"{runs} run(s) of {size} cases: {sum(remaining)} cases left, about "
             f"{sum(remaining) * per_case} requests, {per_day} cases a day: {len(days)} day(s)."]
    started = {i for i, path in enumerate(paths) if path.exists()}
    for number, work in enumerate(days, 1):
        lines += ["", f"# Day {number}"]
        for i in work:
            if i in started:
                command = ["uv", "run", "evals/run_eval.py", "--resume", str(paths[i])]
            else:
                command = ["uv", "run", "evals/run_eval.py", "--no-cache", "--split", split,
                           *(["--original"] if original else []), *(["--model", model] if model else []),
                           "--out", str(paths[i])]
                started.add(i)
            lines.append(shlex.join(command))
    if days:
        lines += ["", "Each command stops by itself when the quota runs out. If one saves nothing, its file",
                  "does not exist yet: run this planner again the next day instead of using --resume.",
                  "", "Then: " + shlex.join(["uv", "run", "evals/compare.py", *map(str, paths)])]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=["dev", "heldout"], default="dev")
    parser.add_argument("--original", action="store_true", help="Only the 10 original cases")
    parser.add_argument("--runs", type=int, default=3, help="Repeats (default 3)")
    parser.add_argument("--quota", type=int, default=100, help="Requests a day (default 100)")
    parser.add_argument("--requests-per-case", type=int, default=8, help="Default 8")
    parser.add_argument("--model", default=None, help="Groq model id")
    parser.add_argument("--tag", default="planned", help="Names the run files; change it for a new set")
    args = parser.parse_args()
    try:
        print(report(args.split, args.runs, args.quota, args.requests_per_case, args.original, args.model, args.tag))
    except ValueError as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
