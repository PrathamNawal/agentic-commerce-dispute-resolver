import json

import pytest

from evals.compare import compare, mcnemar_exact, wilson
from src.tools.transaction_log import load_all_disputes

DEV = load_all_disputes("dev")[:12]


def rows(disputes, wrong=0):
    """Rows that get every decision right except the first `wrong` ones."""
    return [
        {
            "dispute_id": d["id"], "gold_resolution": d["gold_resolution"], "gold_fault": d["gold_fault"],
            "fault_hypothesis": d["gold_fault"],
            "predicted_decision": "nothing" if i < wrong else d["gold_resolution"],
        }
        for i, d in enumerate(disputes)
    ]


@pytest.fixture
def make(tmp_path):
    def write(name, run_rows, model="m", code="c"):
        path = tmp_path / name
        path.write_text(json.dumps({"model_id": model, "code_version": code, "n_disputes": len(run_rows), "rows": run_rows}))
        return path

    return write


def baseline(make, wrong=0, disputes=DEV):
    path = make("base.json", [])
    path.write_text(json.dumps({"dev_rows": rows(disputes, wrong), "heldout_rows": []}))
    return path


def test_statistics_match_known_values():
    assert wilson(0.5, 10) == pytest.approx((0.2366, 0.7634), abs=1e-4)
    assert mcnemar_exact(0, 6) == pytest.approx(0.03125)
    assert mcnemar_exact(3, 3) == 1.0 and mcnemar_exact(0, 0) == 1.0


def test_only_shared_cases_count_and_repeats_are_averaged(make):
    runs = [make("a.json", rows(DEV[:10])), make("b.json", rows(DEV[:8], wrong=4))]
    report = compare(runs, baseline(make))
    assert "8 shared cases" in report and f"{DEV[8]['id']}, {DEV[9]['id']}" in report
    assert "Decision accuracy: 75% (runs 50% to 100%)" in report
    assert "too small to call a winner" in report


def test_a_clear_difference_names_a_winner(make):
    report = compare([make("a.json", rows(DEV))], baseline(make, wrong=8))
    assert "The agents got more decisions right" in report and "too small" not in report


@pytest.mark.parametrize("change", [{"model": "other"}, {"code": "other"}])
def test_mixed_runs_are_refused_unless_allowed(make, change):
    runs = [make("a.json", rows(DEV)), make("b.json", rows(DEV), **change)]
    with pytest.raises(ValueError, match="not mixing"):
        compare(runs, baseline(make))
    assert "Mixed on request" in compare(runs, baseline(make), allow_mixed=True)


def test_unreviewed_heldout_labels_are_flagged(make, monkeypatch):
    held = load_all_disputes("heldout")[:3]
    assert "NOT QUOTABLE" not in compare([make("ok.json", rows(held))], baseline(make, disputes=held))
    unchecked = [{**d, "label_reviewed": False} for d in load_all_disputes()]
    monkeypatch.setattr("evals.compare.load_all_disputes", lambda split=None: unchecked)
    report = compare([make("a.json", rows(held))], baseline(make, disputes=held))
    assert "NOT QUOTABLE" in report and held[0]["id"] in report.split("## Labels not reviewed")[1]


def test_nothing_in_common_is_an_error(make):
    with pytest.raises(ValueError, match="no case id"):
        compare([make("a.json", rows(DEV[:2]))], baseline(make, disputes=DEV[2:4]))
