import json

import pytest

from evals.plan_runs import plan, report
from evals.run_eval import code_version


def test_leftover_quota_starts_the_next_run_the_same_day():
    assert plan([10, 10], 12) == [[0, 1], [1]]
    assert plan([0, 0], 12) == []


def test_a_fresh_plan_starts_each_run_once_then_resumes(tmp_path):
    text = report("dev", 1, 100, 8, runs_dir=tmp_path)
    assert "31 cases left" in text and "12 cases a day: 3 day(s)" in text
    assert text.count("--no-cache") == 1 and text.count("run_eval.py --resume") == 2


def test_saved_progress_is_resumed_not_overwritten(tmp_path):
    saved = {"n_disputes": 31, "n_completed": 24, "code_version": code_version()}
    path = tmp_path / "eval_planned_dev_run1.json"
    path.write_text(json.dumps(saved))
    text = report("dev", 1, 100, 8, runs_dir=tmp_path)
    assert "7 cases left" in text and "--no-cache" not in text and f"--resume {path}" in text
    path.write_text(json.dumps(saved | {"code_version": "old"}))
    with pytest.raises(ValueError, match="new --tag"):
        report("dev", 1, 100, 8, runs_dir=tmp_path)


def test_a_quota_too_small_for_one_case_is_an_error():
    with pytest.raises(ValueError):
        report("dev", 1, 7, 8)


def test_new_work_is_not_planned_beside_runs_it_cannot_be_compared_with(tmp_path):
    """compare.py refuses mixed code or models, so planning them would waste the quota."""
    done = {"n_disputes": 31, "n_completed": 31, "code_version": code_version(), "model_id": "a"}
    path = tmp_path / "eval_planned_dev_run1.json"
    path.write_text(json.dumps(done | {"code_version": "old"}))
    with pytest.raises(ValueError, match="new --tag"):
        report("dev", 2, 100, 8, model="a", runs_dir=tmp_path)
    path.write_text(json.dumps(done))
    with pytest.raises(ValueError, match="new --tag"):
        report("dev", 2, 100, 8, model="b", runs_dir=tmp_path)
    assert "31 cases left" in report("dev", 2, 100, 8, model="a", runs_dir=tmp_path)
    path.write_text(json.dumps(done | {"code_version": "old"}))
    assert "0 cases left" in report("dev", 1, 100, 8, model="a", runs_dir=tmp_path)


def test_a_selection_with_no_cases_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no cases"):
        report("heldout", 1, 100, 8, original=True, runs_dir=tmp_path)
