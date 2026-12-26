"""Runs the real orchestrator with scripted model answers. No network, no key."""

import json

import pytest

from src import orchestrator
from src.schemas import IntakeSummary, PolicyFinding, Resolution, ReviewScore
from src.tools import escalation_queue
from src.tools.transaction_log import load_all_disputes

DISPUTES = load_all_disputes()


@pytest.fixture(autouse=True)
def queue_path(tmp_path, monkeypatch):
    path = tmp_path / "escalations.json"
    monkeypatch.setattr(escalation_queue, "QUEUE_PATH", path)
    return path


def script(monkeypatch, fault, supports="refund", confidence="high", flag=False, safety=False):
    """A model that is confident, always wants a refund, and never asks for a person."""
    replies = {
        IntakeSummary: IntakeSummary(dispute_id="X", fault_hypothesis=fault, safety_risk=safety, summary="s", key_facts=["f"]),
        PolicyFinding: PolicyFinding(applicable_policy="p", policy_source="s", supports_resolution=supports, confidence=confidence),
        Resolution: Resolution(decision="refund", requires_human_review=flag, amount_usd=1.0, rationale="r", buyer_response_draft="b"),
        ReviewScore: ReviewScore(decision_correct=True, cites_policy=True, tone_appropriate=True, score=90, notes=""),
    }
    monkeypatch.setattr(orchestrator, "_run_stage", lambda build, prompt, schema, **kw: replies[schema])


@pytest.mark.parametrize("dispute", [d for d in DISPUTES if d["gold_resolution"] == "escalate"], ids=lambda d: d["id"])
def test_every_must_escalate_case_reaches_a_person_with_the_model_flag_ignored(dispute, monkeypatch, queue_path):
    script(monkeypatch, fault=dispute["gold_fault"], safety=dispute["gold_safety_risk"])
    result = orchestrator.resolve_dispute(dispute["id"])
    assert result.escalation.required and not result.escalation.model_flagged
    assert result.resolution.requires_human_review
    queued = json.loads(queue_path.read_text())
    assert [q["dispute_id"] for q in queued] == [dispute["id"]] and queued[0]["escalation_reason"]


@pytest.mark.parametrize("dispute", [d for d in DISPUTES if d["transaction"]["amount_usd"] > 200], ids=lambda d: d["id"])
def test_the_amount_rule_holds_even_when_every_model_judgement_is_wrong(dispute, monkeypatch):
    script(monkeypatch, fault="buyer_remorse")
    assert orchestrator.resolve_dispute(dispute["id"]).escalation.required


@pytest.mark.parametrize("dispute", [d for d in DISPUTES if d["gold_resolution"] != "escalate"], ids=lambda d: d["id"])
def test_clear_cases_are_not_sent_to_a_person(dispute, monkeypatch, queue_path):
    script(monkeypatch, fault=dispute["gold_fault"], safety=dispute["gold_safety_risk"])
    assert not orchestrator.resolve_dispute(dispute["id"]).escalation.required
    assert not queue_path.exists()


class FakeAgent:
    def __init__(self, content):
        self.content, self.model = content, "m"

    def run(self, prompt):
        return self


def test_run_stage_records_who_answered_and_can_refuse_fallback(monkeypatch):
    good = ReviewScore(decision_correct=True, cites_policy=True, tone_appropriate=True, score=1, notes="")
    monkeypatch.setattr(orchestrator, "available_fallback_providers", lambda: ["openrouter"])
    build = lambda provider: FakeAgent(good if provider == "openrouter" else "429 rate_limit")

    served = {}
    assert orchestrator._run_stage(build, "p", ReviewScore, served_by=served) is good
    assert served == {"ReviewScore": "openrouter/m"}
    with pytest.raises(orchestrator.CapacityExhaustedError):
        orchestrator._run_stage(build, "p", ReviewScore, allow_fallback=False)


def test_the_resolution_agent_is_told_about_a_safety_risk(monkeypatch):
    script(monkeypatch, fault="merchant_error", safety=True)
    scripted, prompts = orchestrator._run_stage, {}

    def spy(build, prompt, schema, **kw):
        prompts[schema] = prompt
        return scripted(build, prompt, schema, **kw)

    monkeypatch.setattr(orchestrator, "_run_stage", spy)
    orchestrator.resolve_dispute("D-030")
    assert "Possible safety risk: True" in prompts[Resolution]
