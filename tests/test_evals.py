import json

import pytest

from evals import run_eval as ev
from evals.metrics import summarise
from src.exceptions import CapacityExhaustedError


def row(id_, gold, predicted, gold_fault="agent_error", fault="agent_error"):
    return {"dispute_id": id_, "gold_resolution": gold, "predicted_decision": predicted, "gold_fault": gold_fault,
            "fault_hypothesis": fault, "decision_match": gold == predicted, "review_score": 80}


def test_metrics():
    m = summarise([row("a", "escalate", "refund", "disclosure_failure"), row("b", "escalate", "escalate", "unclear", "unclear"),
                   row("c", "refund", "refund"), row("d", "deny", "escalate", fault="unclear")])
    assert (m["decision_accuracy"], m["must_escalate_recall"], m["needless_escalation_rate"]) == (0.5, 0.5, 0.5)
    assert m["missed_escalations"] == ["a"] and m["fault_accuracy"] == 0.5
    assert summarise([])["decision_accuracy"] is None


def test_running_out_of_quota_keeps_finished_cases_and_resumes(tmp_path, monkeypatch):
    path, calls, budget = tmp_path / "run.json", [], [3]

    def fake(dispute, run):
        if budget[0] == 0:
            raise CapacityExhaustedError("429")
        budget[0] -= 1
        calls.append(dispute["id"])
        return row(dispute["id"], dispute["gold_resolution"], dispute["gold_resolution"])

    monkeypatch.setattr(ev, "score_dispute", fake)
    ev.run_eval(ev.new_run("dev", True, "m", False, False), path)
    saved = json.loads(path.read_text())
    assert saved["n_completed"] == 3 and not saved["complete"]
    assert ev.gate_failures(saved, 0.5, 1.0) == ["only 3 of 10 cases finished"]

    budget[0] = 99
    done = ev.run_eval(saved, path)
    assert done["complete"] and len(calls) == len(set(calls)) == 10
    assert ev.gate_failures(done, 0.5, 1.0) == []


def test_no_file_is_left_behind_when_the_first_case_fails(tmp_path, monkeypatch):
    def fail(dispute, run):
        raise CapacityExhaustedError("429")

    monkeypatch.setattr(ev, "score_dispute", fail)
    with pytest.raises(SystemExit):
        ev.run_eval(ev.new_run("dev", True, "m", False, False), tmp_path / "run.json")
    assert not list(tmp_path.iterdir())


def test_the_gate_fails_on_low_or_missing_scores():
    run = {"complete": True, "decision_accuracy": 0.4, "must_escalate_recall": None}
    assert len(ev.gate_failures(run, 0.5, 1.0)) == 2


def test_the_app_loads_and_shows_a_saved_run(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    run = ev.new_run("dev", True, "m", False, False)
    run["rows"] = [row("D-001", "replace", "replace") | {"suggested_decision": "replace"}]
    ev.save(run, ev.RUNS_DIR / "eval_zzz_test_only.json")
    try:
        app = AppTest.from_file(str(ev.ROOT / "app.py"), default_timeout=30).run()
    finally:
        (ev.RUNS_DIR / "eval_zzz_test_only.json").unlink()
    assert not app.exception
    assert len(app.radio[0].options) == 10
    assert any("1 of 10 cases" in c.value for c in app.caption)


@pytest.mark.parametrize("setting", [None, "0", "1"])
def test_the_review_queue_is_read_only_unless_switched_on(tmp_path, monkeypatch, setting):
    from streamlit.testing.v1 import AppTest

    from src.tools import escalation_queue as queue

    monkeypatch.setattr(queue, "QUEUE_PATH", tmp_path / "escalations.json")
    queue.queue_for_review("D-001", "refund", 10.0, "why", "rule")
    item = queue.load_queue()[0]
    # set to "" rather than deleted, so the app's load_dotenv cannot turn it on from a local .env
    monkeypatch.setenv("REVIEW_ACTIONS", setting or "")

    app = AppTest.from_file(str(ev.ROOT / "app.py"), default_timeout=30).run()
    assert not app.exception
    shown = any(b.label == "Approve" for b in app.button)
    assert shown == (setting == "1")

    if setting == "1":
        queue.update_human_action("D-001", item["queued_at"], "approve")
        assert queue.load_queue()[0]["status"] == "approved"
    else:
        assert any("read-only" in i.value for i in app.info)
        with pytest.raises(PermissionError):
            queue.update_human_action("D-001", item["queued_at"], "approve")
        assert queue.load_queue() == [item]
