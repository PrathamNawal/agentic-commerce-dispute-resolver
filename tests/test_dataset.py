from pathlib import Path

from src.schemas import IntakeSummary
from src.tools.transaction_log import load_all_disputes, lookup_dispute

ROOT = Path(__file__).resolve().parent.parent
DISPUTES = load_all_disputes()


def test_size_splits_and_unique_ids():
    assert len(DISPUTES) >= 50 and len({d["id"] for d in DISPUTES}) == len(DISPUTES)
    dev, heldout = load_all_disputes("dev"), load_all_disputes("heldout")
    assert len(heldout) >= 20 and len(dev) + len(heldout) == len(DISPUTES)
    assert sum(d["source"] == "original" for d in dev) == 10


def test_gold_labels_agree_with_the_rules():
    faults = set(IntakeSummary.model_fields["fault_hypothesis"].annotation.__args__)
    for d in DISPUTES:
        assert d["gold_fault"] in faults, d["id"]
        assert (d["gold_resolution"] == "escalate") == (d["escalation_rule"] is not None), d["id"]
        if d["transaction"]["amount_usd"] > 200 or d["gold_fault"] in ("unclear", "disclosure_failure") or d["gold_safety_risk"]:
            assert d["gold_resolution"] == "escalate", d["id"]


def test_the_agents_never_see_the_answers():
    for d in DISPUTES:
        assert not {"gold_resolution", "gold_rationale", "gold_fault", "gold_safety_risk", "escalation_rule", "split", "label"} & set(lookup_dispute(d["id"]))


def test_heldout_cases_are_not_quoted_in_any_prompt():
    prompts = "".join(p.read_text() for p in (ROOT / "src" / "agents").glob("*.py"))
    for d in load_all_disputes("heldout"):
        assert d["id"] not in prompts and d["transaction"]["item"] not in prompts


def test_the_retired_model_is_gone():
    from src.model_config import build_model
    assert "llama" not in build_model().id
    for p in [*ROOT.glob("*.py"), *(ROOT / "src").rglob("*.py"), *(ROOT / "evals").glob("*.py")]:
        assert "llama-3.3-70b-versatile" not in p.read_text(), p
