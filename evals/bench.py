"""Scores many cases across free runners with a local open model. See .github/workflows/bench.yml.

    python -m evals.bench shard 3 20      # this runner's share of bench/jobs.json
    python -m evals.bench join shards     # merge the shards into bench/results.json
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def shard(number: int, total: int) -> None:
    from evals.run_eval import score_dispute
    from src.tools.transaction_log import load_all_disputes

    job = json.loads((ROOT / "bench" / "jobs.json").read_text())
    disputes = {d["id"]: d for d in load_all_disputes()}
    run = {"model_id": job["model"], "cache_used": False, "fallback_allowed": False, "rows": []}
    out = ROOT / "shard" / f"{number}.json"
    out.parent.mkdir(exist_ok=True)
    started = time.time()
    for case_id in job["ids"][number - 1 :: total]:
        if time.time() - started > 150 * 60:
            break  # leave time to upload what is done
        try:
            row = score_dispute(disputes[case_id], run)
        except Exception as e:  # a case the model cannot finish counts as wrong, and is listed
            row = {"dispute_id": case_id, "error": f"{type(e).__name__}: {e}"[:400]}
        run["rows"].append(row)
        out.write_text(json.dumps(run["rows"]))
        print(case_id, row.get("predicted_decision", "ERROR"), flush=True)


def join(folder: str) -> None:
    job = json.loads((ROOT / "bench" / "jobs.json").read_text())
    rows = [r for f in sorted(Path(folder).rglob("*.json")) for r in json.loads(f.read_text())]
    rows.sort(key=lambda r: r["dispute_id"])
    missing = sorted(set(job["ids"]) - {r["dispute_id"] for r in rows})
    (ROOT / "bench" / "results.json").write_text(json.dumps({**job, "missing": missing, "rows": rows}, indent=1) + "\n")


if __name__ == "__main__":
    shard(int(sys.argv[2]), int(sys.argv[3])) if sys.argv[1] == "shard" else join(sys.argv[2])
